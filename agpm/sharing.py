"""Owner controls, opt-in sharing and account-scoped discovery."""
import json
import secrets
import time
from fastapi import HTTPException, Query, Request, Response
from . import access
from .package import COMPOSITES, normalize_tags

P = "/api/t/{tenant}/plugins/{name}"
V = "/api/t/{tenant}/releases/{name}/{version}"
INVALID = "链接已失效或无权访问，请向分享人索取新链接"


def resource_tags(db, tenant, name):
    row = db.execute("SELECT tags FROM plugin_tags WHERE tenant=? AND name=?", (tenant, name)).fetchone()
    return json.loads(row[0]) if row else []


def checked_tags(values):
    try:
        return normalize_tags(values)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


def save_tags(db, tenant, name, values):
    tags = checked_tags(values)
    db.execute("""INSERT INTO plugin_tags VALUES(?,?,?)
        ON CONFLICT(tenant,name) DO UPDATE SET tags=excluded.tags""", (tenant, name, json.dumps(tags)))
    return tags


def matches(meta, tenant, tags, query, kind, required=None):
    if kind and meta["type"] != kind:
        return False
    if required and not required.issubset(tag.casefold() for tag in tags):
        return False
    text = (tenant + "/" if tenant else "") + " ".join([meta["name"], meta["title"], meta["description"], *tags])
    return query.strip().casefold() in text.casefold()


def versions(db, tenant, name):
    for row in db.execute(
        "SELECT version,status,manifest FROM releases WHERE tenant=? AND name=? ORDER BY created DESC",
        (tenant, name),
    ):
        meta = json.loads(row["manifest"])
        yield dict(version=row["version"], status=row["status"],
                   references=meta.get("references", []) if meta["type"] in COMPOSITES else [])


def summary(db, tenant, name):
    args = tenant, name, time.time()
    # Multiple historical links can coexist. Preserve each token, expiry and set of claims.
    links = db.execute(
        """SELECT id,expires_at,(SELECT count(*) FROM link_claims WHERE link_id=l.id AND revoked_at IS NULL) AS claims
        FROM release_links l WHERE tenant=? AND name=? AND revoked_at IS NULL AND expires_at>? ORDER BY id""",
        args,
    ).fetchall()
    grants = db.execute(
        """SELECT g.id,consumer_tenant,label,status,expires_at FROM release_team_grants g
        JOIN tenants t ON t.id=g.consumer_tenant WHERE tenant=? AND name=?
        AND (status='active' OR (status='pending' AND expires_at>?)) ORDER BY g.id""",
        args,
    )
    return dict(links=list(map(dict, links)), grants=list(map(dict, grants)))


def legacy_versions(db, tenant, name, state):
    # Old pages expect the resource audience on each version.
    link = state["links"][0] if state["links"] else None
    return [dict(v, link=link, grants=state["grants"]) for v in versions(db, tenant, name)]


def available(db, tenant, name):
    if (not access.sharing() or db.execute(
        "SELECT 1 FROM plugin_hides WHERE tenant=? AND name=?", (tenant, name)
    ).fetchone()):
        raise HTTPException(404, INVALID)
    return access.policy(db, tenant, name)


def register(app, database, actor, role, log, rate, field, token_hash, origin, version_key):
    def latest(db, tenant, name):
        rows = db.execute(
            """SELECT version,manifest,json_extract(descriptor,'$.sha256') AS sha256 FROM releases
            WHERE tenant=? AND name=? AND status='published'""", (tenant, name)
        )
        return max(rows, key=lambda row: version_key(row["version"]), default=None)

    def shareable(db, tenant, name):
        policy = available(db, tenant, name)
        release = latest(db, tenant, name)
        if not release:
            raise HTTPException(404, INVALID)
        return policy, release

    def owner(db, request, tenant, name, body=None, *, allow_cli=False):
        user = actor(db, request, web=not allow_cli, manage_access=allow_cli)
        if not db.execute(
            """SELECT 1 FROM plugin_owners JOIN members USING(tenant)
            WHERE tenant=? AND name=? AND owner=? AND user=owner AND role IN ('admin','publisher')""",
            (tenant, name, user),
        ).fetchone():
            raise HTTPException(403, "仅所有者可管理分享")
        policy = access.policy(db, tenant, name)
        if body is not None:
            access.check_revision(policy, body.get("revision"))
        return user, policy

    @app.put(P + "/tags")
    def change_tags(request: Request, tenant: str, name: str, body: dict):
        with database(write=True) as db:
            user, _ = owner(db, request, tenant, name, body)
            if db.execute("SELECT 1 FROM plugin_hides WHERE tenant=? AND name=?", (tenant, name)).fetchone():
                raise HTTPException(409, "隐藏期间不能修改资源标签")
            tags = save_tags(db, tenant, name, body.get("tags"))
            log(db, tenant, user, "tags", name)
            return dict(tags=tags, revision=access.bump(db, tenant, name, user))

    @app.get(P + "/access")
    def panel(request: Request, tenant: str, name: str):
        with database(write=True) as db:
            user, row = owner(db, request, tenant, name, allow_cli=True)
            state = summary(db, tenant, name)
            return dict(row) | dict(
                versions=sorted(legacy_versions(db, tenant, name, state), key=lambda v: version_key(v["version"]), reverse=True),
                sharingState=state,
                sharing=access.sharing(),
                hidden=bool(
                    db.execute("SELECT 1 FROM plugin_hides WHERE tenant=? AND name=?", (tenant, name)).fetchone()
                ),
                maintainers=[
                    r[0]
                    for r in db.execute(
                        "SELECT user FROM plugin_maintainers WHERE tenant=? AND name=? ORDER BY user",
                        (tenant, name),
                    )
                ],
            )

    @app.post(V + "/links")
    @app.post(V + "/links/{id}/revoke")
    @app.post(V + "/team-grants/batch")
    def obsolete():
        raise HTTPException(409, "分享已改为整项资源，请刷新页面后确认授权范围")

    @app.put(P + "/access")
    def scope_change(request: Request, tenant: str, name: str, body: dict):
        with database(write=True) as db:
            user, row = owner(db, request, tenant, name, body, allow_cli=True)
            scope = field(body, "scope")
            scopes = ["restricted", "team", "platform"]
            revoke = body.get("revoke_all", False)
            if scope not in scopes or type(revoke) != bool:
                raise HTTPException(422)
            if (request.state.session_kind != "web" and scope == "platform" and row["scope"] != scope
                    and body.get("confirm_platform") is not True):
                raise HTTPException(422, "请明确确认平台公开")
            if (
                scopes.index(scope) > scopes.index(row["scope"])
                and db.execute("SELECT 1 FROM plugin_hides WHERE tenant=? AND name=?", (tenant, name)).fetchone()
            ):
                raise HTTPException(409, "隐藏期间不能扩大范围")
            if revoke:
                access.terminate(db, tenant, name, user)
            db.execute("UPDATE plugin_access SET scope=? WHERE tenant=? AND name=?", (scope, tenant, name))
            log(db, tenant, user, "access", json.dumps([name, row["scope"], scope, revoke]))
            return dict(scope=scope, revision=access.bump(db, tenant, name, user))

    @app.post(P + "/links")
    def link(request: Request, tenant: str, name: str, body: dict):
        with database(write=True) as db:
            user, row = owner(db, request, tenant, name, body)
            rate(request, ("link", user), 30)
            policy, release = shareable(db, tenant, name)
            if policy["scope"] == "platform":
                raise HTTPException(409, "平台公开时请复制普通地址")
            days = body.get("days", 7)
            if type(days) != int or days not in (1, 7, 30):
                raise HTTPException(422)
            now = time.time()
            coords = tenant, name
            current = [link["id"] for link in summary(db, tenant, name)["links"]]
            if current != body.get("replace_ids", []):
                raise HTTPException(409, "链接已变化，请刷新")
            db.execute(
                "UPDATE release_links SET revoked_at=? WHERE tenant=? AND name=? AND revoked_at IS NULL",
                (now, *coords),
            )
            token = secrets.token_urlsafe(32)
            expires = now + days * 86400
            id = db.execute(
                "INSERT INTO release_links VALUES(NULL,?,?,?,?,?,NULL,?,?)",
                (*coords, release["version"], token_hash(token), expires, user, now),
            ).lastrowid
            log(
                db,
                tenant,
                user,
                "reset_link" if current else "link",
                json.dumps([name, id, current]),
            )
            return dict(id=id, token=token, expires_at=expires, revision=access.bump(db, tenant, name, user))

    @app.post(P + "/links/{id}/revoke")
    def revoke(request: Request, tenant: str, name: str, id: int, body: dict):
        with database(write=True) as db:
            user, _ = owner(db, request, tenant, name, body)
            if not db.execute(
                """UPDATE release_links SET revoked_at=? WHERE tenant=? AND name=?
                    AND id=? AND revoked_at IS NULL AND expires_at>?""",
                (time.time(), tenant, name, id, time.time()),
            ).rowcount:
                raise HTTPException(409, "链接已失效")
            log(db, tenant, user, "revoke_link", json.dumps([name, id]))
            return dict(revision=access.bump(db, tenant, name, user))

    @app.post("/api/share/resume")
    def resume(request: Request, response: Response, body: dict):
        rate(request, "resume", 30)
        secret = secrets.token_urlsafe(32)
        with database(write=True) as db:
            db.execute(
                "DELETE FROM share_resumes WHERE expires_at<=? OR resume_hash=?",
                (time.time(), token_hash(request.cookies.get("share_resume", ""))),
            )
            db.execute(
                "INSERT INTO share_resumes VALUES(?,?,?)",
                (token_hash(secret), token_hash(field(body, "token")), time.time() + 300),
            )
        response.set_cookie(
            "share_resume", secret, max_age=300, secure=origin.startswith("https:"), httponly=True, samesite="lax"
        )
        response.set_cookie("share_pending", "1", max_age=300, secure=origin.startswith("https:"), samesite="lax")
        return {"ok": True}

    @app.post("/api/share/preview")
    @app.post("/api/share/claim")
    def claim(request: Request, response: Response, body: dict):
        with database(write=True) as db:
            user = actor(db, request, web=True)
            rate(request, ("claim", user), 60)
            resume_hash = token_hash(request.cookies.get("share_resume", ""))
            if "token" in body:
                hashed = token_hash(field(body, "token"))
            else:
                saved = db.execute(
                    "SELECT token_hash FROM share_resumes WHERE resume_hash=? AND expires_at>?",
                    (resume_hash, time.time()),
                ).fetchone()
                hashed = saved[0] if saved else ""
            row = db.execute(
                """SELECT id,tenant,name,expires_at FROM release_links
                WHERE token_hash=? AND revoked_at IS NULL AND expires_at>?""", (hashed, time.time())
            ).fetchone()
            if not row:
                raise HTTPException(404, INVALID)
            _, release = shareable(db, row["tenant"], row["name"])
            row = dict(row, version=release["version"], title=json.loads(release["manifest"])["title"])
            args = row["id"], user
            if db.execute(
                "SELECT 1 FROM link_claims WHERE link_id=? AND user=? AND revoked_at IS NOT NULL", args
            ).fetchone():
                raise HTTPException(404, INVALID)
            if request.url.path.endswith("/claim"):
                if db.execute(
                    "INSERT OR IGNORE INTO link_claims VALUES(?,?,?,NULL)", (*args, time.time())
                ).rowcount:
                    access.bump(db, row["tenant"], row["name"], user)
                    log(db, row["tenant"], user, "claim", json.dumps([row["name"], row["version"], row["id"]]))
                db.execute("DELETE FROM share_resumes WHERE resume_hash=?", (resume_hash,))
                response.delete_cookie("share_resume")
                response.delete_cookie("share_pending")
            return dict(row)

    @app.get(P + "/share-targets")
    def targets(
        request: Request, tenant: str, name: str, q: str = "", offset: int = 0, limit: int = 50
    ):
        with database(write=True) as db:
            user, _ = owner(db, request, tenant, name)
            rate(request, ("targets", user), 120)
            if offset < 0 or not 1 <= limit <= 100:
                raise HTTPException(422)
            rows = [
                dict(r)
                for r in db.execute(
                    """SELECT id,label FROM tenants JOIN team_settings ON id=tenant
                WHERE accept_invitations AND id<>? ORDER BY id""",
                    (tenant,),
                )
                if q.casefold() in " ".join(r).casefold()
            ][offset : offset + limit]
            refs = {ref for v in versions(db, tenant, name) if v["status"] == "published" for ref in v["references"]}
            for r in rows:
                r["uncovered"] = sum(
                    not db.execute(
                        """SELECT 1 FROM releases JOIN plugin_access USING(tenant,name)
                    WHERE tenant=? AND name=? AND version=? AND status='published' AND (scope='platform' OR EXISTS
                    (SELECT 1 FROM release_team_grants g WHERE g.tenant=releases.tenant AND g.name=releases.name
                    AND g.consumer_tenant=? AND g.status='active'))""",
                        (tenant, *ref.split("@"), r["id"]),
                    ).fetchone()
                    for ref in refs
                )
            return rows

    @app.post(P + "/team-grants/batch")
    def batch(request: Request, tenant: str, name: str, body: dict):
        with database(write=True) as db:
            user, _ = owner(db, request, tenant, name, body)
            rate(request, ("batch", user), 30)
            action = field(body, "action")
            invite = action == "invite"
            ids = body.get("target_ids" if invite else "grant_ids")
            if (
                action not in ("invite", "revoke")
                or not isinstance(ids, list)
                or not ids
                or any(type(i) != (str if invite else int) for i in ids)
            ):
                raise HTTPException(422)
            ids = list(dict.fromkeys(ids))
            if len(ids) > 50:
                raise HTTPException(422, "每次最多 50 个团队")
            if invite:
                policy, release = shareable(db, tenant, name)
                if policy["scope"] == "platform":
                    raise HTTPException(409, "请先调整范围")
            created, unchanged = [], []
            coords = tenant, name
            now = time.time()
            db.execute(
                """UPDATE release_team_grants SET status='expired' WHERE tenant=? AND name=?
                AND status='pending' AND expires_at<=?""",
                (*coords, now),
            )
            for target in ids:
                if not invite:
                    where = "tenant=? AND name=? AND id=?"
                    if not db.execute(
                        "SELECT 1 FROM release_team_grants WHERE status IN ('active','pending') AND " + where,
                        (*coords, target),
                    ).fetchone():
                        raise HTTPException(409, "授权状态已变化")
                    access.close_grants(db, where, (*coords, target), user)
                    continue
                if (
                    target == tenant
                    or not db.execute(
                        "SELECT 1 FROM team_settings WHERE tenant=? AND accept_invitations", (target,)
                    ).fetchone()
                ):
                    raise HTTPException(422, "团队不可选：" + target)
                old = db.execute(
                    """SELECT status FROM release_team_grants WHERE tenant=? AND name=? AND consumer_tenant=?
                    AND status IN ('active','pending')""",
                    (*coords, target),
                ).fetchone()
                if old:
                    unchanged.append(dict(target_id=target, status=old[0]))
                    continue
                id = db.execute(
                    """INSERT INTO release_team_grants VALUES(NULL,?,?,?,?,'pending',?,?,NULL,NULL,NULL)""",
                    (*coords, release["version"], target, user, now + 604800),
                ).lastrowid
                access.audit_grant(
                    db,
                    db.execute("SELECT * FROM release_team_grants WHERE id=?", (id,)).fetchone(),
                    user,
                    "invite",
                )
                created.append(target)
            revision = (
                access.bump(db, tenant, name, user) if created else access.policy(db, tenant, name)["revision"]
            )
            return dict(created=created, unchanged=unchanged, revision=revision)

    @app.get("/api/t/{tenant}/share-inbox")
    def inbox(request: Request, tenant: str):
        with database() as db:
            role(db, tenant, actor(db, request, web=True), ("admin",))
            items = []
            paused = not access.sharing()
            for grant in db.execute(
                """SELECT id,tenant,name,status,expires_at FROM release_team_grants
                WHERE consumer_tenant=? AND (status='active' OR (status='pending' AND expires_at>?))""",
                (tenant, time.time()),
            ):
                release = None if paused else latest(db, grant["tenant"], grant["name"])
                meta = json.loads(release["manifest"]) if release else {}
                items.append(dict(grant, paused=paused, title=meta.get("title", grant["name"]), type=meta.get("type"),
                                  version=release["version"] if release else None,
                                  permissions=json.dumps(meta["permissions"], ensure_ascii=False) if meta.get("permissions") else None,
                                  sha256=release["sha256"] if release else None))
            return items

    @app.post("/api/t/{tenant}/share-inbox/{id}/decision")
    def decide(request: Request, tenant: str, id: int, body: dict):
        with database(write=True) as db:
            user = actor(db, request, web=True)
            role(db, tenant, user, ("admin",))
            status = {"accept": "active", "decline": "declined", "unsubscribe": "revoked"}.get(
                field(body, "decision")
            )
            if not status:
                raise HTTPException(422)
            row = db.execute(
                """SELECT * FROM release_team_grants WHERE consumer_tenant=? AND id=? AND status=?
                AND (status='active' OR expires_at>?)""",
                (tenant, id, "active" if status == "revoked" else "pending", time.time()),
            ).fetchone()
            if not row:
                raise HTTPException(409, "邀请已过期或授权已变化")
            if status == "active":
                if body.get("scope") != "resource":
                    raise HTTPException(409, "请刷新并确认接受整个资源的共享")
                shareable(db, row["tenant"], row["name"])
            db.execute(
                "UPDATE release_team_grants SET status=?,decided_by=?,decided_at=?,revoked_at=? WHERE id=?",
                (status, user, time.time(), time.time() if status == "revoked" else None, id),
            )
            access.audit_grant(db, row, user, status)
            access.bump(db, row["tenant"], row["name"], user)
            return dict(status=status)

    @app.get("/api/catalog")
    @app.get("/api/me/resources")
    @app.get("/api/t/{consumer}/shared-resources")
    @app.get("/api/me/shared-resources")
    @app.get("/api/me/claimed-resources")
    def listings(
        request: Request,
        consumer: str | None = None,
        q: str = "",
        kind: str = "",
        source: str = "",
        offset: int = 0,
        limit: int = 100,
        order: str = "name",
        visible: bool = False,
        tag: list[str] | None = Query(None),
        brief: bool = False,
    ):
        if offset < 0 or not 1 <= limit <= 100:
            raise HTTPException(422)
        view = request.url.path.split("/")[-1]
        # Keep the public-only catalog for existing clients. The market also
        # includes resources the user can manage but cannot currently install.
        all_visible = view == "catalog" and visible
        # The CLI only needs usable releases, never pending or hidden management entries.
        search = all_visible and brief
        market = (all_visible and not search) or view == "resources"
        required = {value.casefold() for value in checked_tags(tag or [])}
        with database(write=True) as db:
            user = actor(db, request)
            if consumer:
                role(db, consumer, user)
            rate(request, ("discovery", user), 240)
            groups = {}
            rows = db.execute(
                """SELECT r.tenant,r.name,r.version,r.status,r.created,r.manifest,a.scope,o.owner,m.role,p.user AS maintainer,t.tags,
                    json_array_length(descriptor,'$.files') AS fileCount FROM releases r JOIN plugin_access a USING(tenant,name)
                    LEFT JOIN plugin_tags t USING(tenant,name)
                    JOIN plugin_owners o USING(tenant,name) LEFT JOIN members m ON m.tenant=r.tenant AND m.user=?
                    LEFT JOIN plugin_maintainers p ON p.tenant=r.tenant AND p.name=r.name AND p.user=?
                    WHERE (?='' OR r.tenant=?) AND (r.status='published' OR
                        (? AND (o.owner=? OR p.user IS NOT NULL)))""",
                (user, user, source, source, market, user),
            )
            for r in sorted(
                rows, key=lambda r: (r["status"] == "published", version_key(r["version"])), reverse=True
            ):
                t, n, v = r["tenant"], r["name"], r["version"]
                if search and (t, n) in groups:
                    continue
                owned = r["owner"] == user and r["role"] in ("admin", "publisher")
                maintained = bool(r["maintainer"]) and r["role"] != "reviewer"
                routes = access.paths(db, t, n, v, user)
                if search:
                    if not routes:
                        continue
                elif market:
                    if not (owned or maintained or (all_visible and routes)):
                        continue
                elif view == "catalog":
                    if "platform" not in routes:
                        continue
                elif view == "claimed-resources":
                    if "link" not in routes:
                        continue
                elif not any(
                    path == "grant:" + consumer if consumer else path.startswith("grant:") for path in routes
                ):
                    continue
                if (t, n) not in groups:
                    groups[t, n] = dict(
                        tenant=t,
                        manifest=json.loads(r["manifest"]),
                        tags=json.loads(r["tags"]) if r["tags"] else [],
                        scope=r["scope"],
                        status=r["status"],
                        paths=routes,
                        submittedAt=r["created"],
                        fileCount=r["fileCount"],
                        owned=owned,
                        maintainer=maintained,
                        versions=[],
                    )
                if r["status"] == "published":
                    groups[t, n]["versions"].append(v)
            items = [
                i
                for i in groups.values()
                if matches(i["manifest"], i["tenant"], i["tags"], q, kind, required)
            ]
            if market:
                # Only expose activity already visible in the source team's plugin list.
                installs = {(t, n): count for t, n, count in db.execute(
                    """SELECT tenant,name,count(DISTINCT user) FROM events
                    WHERE tenant IN (SELECT tenant FROM members WHERE user=?) AND stage='installed' AND at>=?
                    GROUP BY tenant,name""", (user, time.time() - 30 * 86400))}
                comments = {(t, n): count for t, n, count in db.execute(
                    """SELECT tenant,name,count(*) FROM comments
                    WHERE tenant IN (SELECT tenant FROM members WHERE user=?) GROUP BY tenant,name""", (user,))}
                teams = {row[0] for row in db.execute("SELECT tenant FROM members WHERE user=?", (user,))}
                for item in items:
                    key = item["tenant"], item["manifest"]["name"]
                    if item["tenant"] in teams and access.internal(item["paths"]):
                        item["installs30d"] = installs.get(key, 0)
                    if "team" in item["paths"]:
                        item["comments"] = comments.get(key, 0)
            def sort_key(item):
                rank = 0
                if order == "recent":
                    rank = item["submittedAt"]
                elif order == "popular":
                    rank = item.get("installs30d", -1)
                return -rank, item["manifest"]["name"], item["tenant"]

            items.sort(key=sort_key)
            page = items[offset : offset + limit]
            if search:
                fields = ("name", "version", "type", "title", "description")
                return [dict(tenant=i["tenant"], tags=i["tags"],
                             manifest={k: i["manifest"][k].strip() for k in fields}) for i in page]
            return page
