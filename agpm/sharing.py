"""Owner controls, opt-in sharing and account-scoped discovery."""
import json
import secrets
import time
from fastapi import HTTPException, Query, Request, Response
from . import access, activity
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


def matches(meta, tenant, tags, query, kind, required=None, label=""):
    if kind and meta["type"] != kind:
        return False
    if required and not required.issubset(tag.casefold() for tag in tags):
        return False
    text = (tenant + "/" if tenant else "") + " ".join([meta["name"], meta["title"], meta["description"], *tags, label])
    if meta["type"] == "dsh":
        text += " " + " ".join(plugin["name"] for plugin in meta["dsh"]["plugins"])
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
    users = db.execute("SELECT user FROM plugin_user_grants WHERE tenant=? AND name=? ORDER BY user",
                       (tenant, name))
    return dict(links=list(map(dict, links)), grants=list(map(dict, grants)), users=[r[0] for r in users])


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


def selected(values, kind=str, limit=None):
    if not isinstance(values, list) or any(type(v) is not kind for v in values):
        raise HTTPException(422, "请检查分享对象")
    if kind is int and any(not 0 < v < 2**63 for v in values):
        raise HTTPException(422, "授权标识无效")
    if kind is str and any(not v.strip() or v != v.strip() or len(v) > 100 for v in values):
        raise HTTPException(422, "分享对象标识无效")
    ids = list(dict.fromkeys(values))
    if limit and len(ids) > limit:
        raise HTTPException(422, f"每次最多选择 {limit} 项")
    return ids


def invite_teams(db, tenant, name, version, user, targets):
    now = time.time()
    coords = tenant, name
    db.execute("""UPDATE release_team_grants SET status='expired' WHERE tenant=? AND name=?
                  AND status='pending' AND expires_at<=?""", (*coords, now))
    created, unchanged = [], []
    for target in targets:
        if target == tenant or not db.execute(
            "SELECT 1 FROM team_settings WHERE tenant=? AND accept_invitations", (target,)
        ).fetchone():
            raise HTTPException(422, "团队不可选：" + target)
        old = db.execute(
            """SELECT status FROM release_team_grants WHERE tenant=? AND name=? AND consumer_tenant=?
            AND status IN ('active','pending')""", (*coords, target)
        ).fetchone()
        if old:
            unchanged.append(dict(target_id=target, status=old[0]))
            continue
        grant_id = db.execute(
            """INSERT INTO release_team_grants VALUES(NULL,?,?,?,?,'pending',?,?,NULL,NULL,NULL)""",
            (*coords, version, target, user, now + 604800),
        ).lastrowid
        row = db.execute("SELECT * FROM release_team_grants WHERE id=?", (grant_id,)).fetchone()
        access.audit_grant(db, row, user, "invite")
        created.append(target)
    return created, unchanged


def add_shares(db, tenant, name, version, user, scope, targets, recipients):
    # Called inside the owner's publication or audience transaction.
    if scope == "platform":
        raise HTTPException(409, "平台公开时无需额外授权，请先调整范围")
    if not access.sharing():
        raise HTTPException(409, "平台已暂停分享")
    for recipient in selected(recipients, limit=50):
        if recipient == user or not db.execute(
            "SELECT 1 FROM users WHERE name=? AND name NOT IN (SELECT user FROM disabled_users)", (recipient,)
        ).fetchone():
            raise HTTPException(422, "请填写已登录过平台且未停用的其他账号：" + recipient)
        now = time.time()
        if db.execute("INSERT OR IGNORE INTO plugin_user_grants VALUES(?,?,?,?,?)",
                      (tenant, name, recipient, user, now)).rowcount:
            db.execute("INSERT INTO audit VALUES(?,?,?,?,?)",
                       (tenant, user, "personal:grant", json.dumps([name, recipient]), now))
    if targets:
        return invite_teams(db, tenant, name, version, user, selected(targets, limit=50))[0]
    return []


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

    def checked_scope(db, tenant, name, previous, body):
        scope = field(body, "scope")
        scopes = ("restricted", "team", "platform")
        if scope not in scopes:
            raise HTTPException(422, "请选择使用范围")
        if scopes.index(scope) > scopes.index(previous):
            if db.execute("SELECT 1 FROM plugin_hides WHERE tenant=? AND name=?", (tenant, name)).fetchone():
                raise HTTPException(409, "隐藏期间不能扩大范围")
            if not access.sharing():
                raise HTTPException(409, "平台已暂停分享，不能扩大范围")
        return scope

    def save_scope(db, tenant, name, user, previous, scope, revoke=False):
        db.execute("UPDATE plugin_access SET scope=? WHERE tenant=? AND name=?", (scope, tenant, name))
        log(db, tenant, user, "access", json.dumps([name, previous, scope, revoke]))
        return access.bump(db, tenant, name, user)

    @app.put(P + "/access")
    def scope_change(request: Request, tenant: str, name: str, body: dict):
        with database(write=True) as db:
            user, row = owner(db, request, tenant, name, body, allow_cli=True)
            scope = checked_scope(db, tenant, name, row["scope"], body)
            revoke = body.get("revoke_all", False)
            if type(revoke) != bool:
                raise HTTPException(422)
            if (request.state.session_kind != "web" and scope == "platform" and row["scope"] != scope
                    and body.get("confirm_platform") is not True):
                raise HTTPException(422, "请明确确认平台公开")
            if revoke:
                if body.get("confirm_personal") is not True and summary(db, tenant, name)["users"]:
                    raise HTTPException(409, "还存在个人授权，请刷新页面或升级客户端后确认撤销")
                access.terminate(db, tenant, name, user)
            return dict(scope=scope, revision=save_scope(db, tenant, name, user, row["scope"], scope, revoke))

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

    def revoke_link(db, tenant, name, user, link_id):
        now = time.time()
        if not db.execute(
            """UPDATE release_links SET revoked_at=? WHERE tenant=? AND name=?
                AND id=? AND revoked_at IS NULL AND expires_at>?""",
            (now, tenant, name, link_id, now),
        ).rowcount:
            raise HTTPException(409, "链接已失效")
        log(db, tenant, user, "revoke_link", json.dumps([name, link_id]))

    @app.post(P + "/links/{id}/revoke")
    def revoke(request: Request, tenant: str, name: str, id: int, body: dict):
        with database(write=True) as db:
            user, _ = owner(db, request, tenant, name, body)
            revoke_link(db, tenant, name, user, id)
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

    def reference_options(db, tenant, name, user):
        # A version can be withdrawn after the referencing resource was published.
        # Never offer its other versions as a substitute or follow nested references.
        refs = {ref for v in versions(db, tenant, name) if v["status"] == "published" for ref in v["references"]}
        options = {}
        for ref in sorted(refs):
            child, version = ref.split("@")
            routes = access.paths(db, tenant, child, version, user)
            options[ref] = (bool(routes), "platform" in routes, "owner" in routes and child != name)
        return options

    @app.get("/api/t/{tenant}/share-targets")
    @app.get(P + "/share-targets")
    def targets(
        request: Request, tenant: str, name: str = "", q: str = "", offset: int = 0, limit: int = 50
    ):
        with database(write=True) as db:
            if name:
                user, _ = owner(db, request, tenant, name)
            else:
                user = actor(db, request, web=True)
                role(db, tenant, user, ("admin", "publisher"))
            rate(request, ("targets", user), 120)
            if offset < 0 or not 1 <= limit <= 100:
                raise HTTPException(422)
            if not access.sharing():
                return []
            rows = [
                dict(r)
                for r in db.execute(
                    """SELECT id,label FROM tenants JOIN team_settings ON id=tenant
                WHERE accept_invitations AND id<>? ORDER BY id""",
                    (tenant,),
                )
                if q.casefold() in " ".join(r).casefold()
            ][offset : offset + limit]
            refs = reference_options(db, tenant, name, user) if name else {}
            for r in rows:
                active = {g[0]: g[1] for g in db.execute(
                    """SELECT name,status FROM release_team_grants WHERE tenant=? AND consumer_tenant=?
                       AND (status='active' OR (status='pending' AND expires_at>?))""",
                    (tenant, r["id"], time.time()),
                )} if refs else {}
                missing = [ref for ref, (visible, public, _) in refs.items()
                           if not visible or (not public and active.get(ref.split("@")[0]) != "active")]
                r["uncovered"] = len(missing)
                r["uncovered_refs"] = [ref for ref in missing if refs[ref][0]]
                r["invitable_names"] = sorted({ref.split("@")[0] for ref in missing
                                                if refs[ref][2] and ref.split("@")[0] not in active})
            return rows

    def revoke_grants(db, tenant, name, user, ids, targets=()):
        for grant_id in ids:
            coords = tenant, name, grant_id
            row = db.execute(
                """SELECT consumer_tenant FROM release_team_grants WHERE tenant=? AND name=? AND id=?
                   AND (status='active' OR (status='pending' AND expires_at>?))""", (*coords, time.time())
            ).fetchone()
            if not row:
                raise HTTPException(409, "授权状态已变化")
            if row[0] in targets:
                raise HTTPException(422, "不能同时邀请和撤销同一团队")
            access.close_grants(db, "tenant=? AND name=? AND id=?", coords, user)

    @app.post(P + "/team-grants/batch")
    def batch(request: Request, tenant: str, name: str, body: dict):
        with database(write=True) as db:
            user, _ = owner(db, request, tenant, name, body)
            rate(request, ("batch", user), 30)
            action = field(body, "action")
            invite = action == "invite"
            ids = selected(body.get("target_ids" if invite else "grant_ids"), str if invite else int, 50)
            if action not in ("invite", "revoke") or not ids:
                raise HTTPException(422)
            created, unchanged = [], []
            if invite:
                policy, release = shareable(db, tenant, name)
                if policy["scope"] == "platform":
                    raise HTTPException(409, "请先调整范围")
                created, unchanged = invite_teams(db, tenant, name, release["version"], user, ids)
            else:
                revoke_grants(db, tenant, name, user, ids)
            revision = access.bump(db, tenant, name, user) if created else access.policy(db, tenant, name)["revision"]
            return dict(created=created, unchanged=unchanged, revision=revision)

    @app.put(P + "/audience")
    def audience(request: Request, tenant: str, name: str, body: dict):
        with database(write=True) as db:
            user, row = owner(db, request, tenant, name, body)
            rate(request, ("batch", user), 30)
            scope = checked_scope(db, tenant, name, row["scope"], body)
            targets = selected(body.get("target_ids", []), limit=50)
            recipients = selected(body.get("user_ids", []), limit=50)
            references = selected(body.get("reference_names", []), limit=50)
            removed = selected(body.get("revoke_users", []))
            if set(removed).intersection(recipients):
                raise HTTPException(422, "不能同时授权和撤销同一账号")
            if references and not targets:
                raise HTTPException(422, "请为引用资源选择接收团队")
            created = []
            if targets or recipients:
                release = latest(db, tenant, name)
                if not release or db.execute("SELECT 1 FROM plugin_hides WHERE tenant=? AND name=?", (tenant, name)).fetchone():
                    raise HTTPException(409, "资源已隐藏或暂无在架版本，无法新增分享")
                created = add_shares(db, tenant, name, release["version"], user, scope, targets, recipients)
            if references:
                allowed = {ref.split("@")[0] for ref, (_, public, owned) in reference_options(db, tenant, name, user).items()
                           if owned and not public}
                if not set(references).issubset(allowed):
                    raise HTTPException(422, "仅能邀请本人拥有且可分享的在架直接引用")
                for child in references:
                    policy, release = shareable(db, tenant, child)
                    if add_shares(db, tenant, child, release["version"], user, policy["scope"], targets, []):
                        access.bump(db, tenant, child, user)
            revoke_grants(db, tenant, name, user, selected(body.get("grant_ids", []), int), targets)
            for link_id in selected(body.get("link_ids", []), int):
                revoke_link(db, tenant, name, user, link_id)
            for recipient in removed:
                access.revoke_personal(db, tenant, name, recipient, user)
            revision = save_scope(db, tenant, name, user, row["scope"], scope)
            return dict(scope=scope, revision=revision, created=created)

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
        personal: str = "",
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
            user = actor(db, request, web=bool(personal))
            if consumer:
                role(db, consumer, user)
            rate(request, ("discovery", user), 240)
            groups = {}
            rows = db.execute(
                """SELECT r.tenant,r.name,r.version,r.status,r.created,r.manifest,a.scope,o.owner,m.role,p.user AS maintainer,t.tags,
                    source.label AS sourceLabel,
                    json_array_length(descriptor,'$.files') AS fileCount FROM releases r JOIN plugin_access a USING(tenant,name)
                    JOIN tenants source ON source.id=r.tenant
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
                        sourceLabel=r["sourceLabel"],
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
                if matches(i["manifest"], i["tenant"], i["tags"], q, kind, required, i["sourceLabel"])
            ]
            if personal:
                if not market:
                    raise HTTPException(422, "请在网页资源市场筛选个人资源")
                items = activity.personal_filter(db, user, items, personal)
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
                    rank = item.get("lastUsedAt", item["submittedAt"])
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
