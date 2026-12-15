"""Owner controls, opt-in sharing and account-scoped discovery."""
import json
import secrets
import time
from fastapi import HTTPException, Request, Response
from . import access
from .package import COMPOSITES

P = "/api/t/{tenant}/plugins/{name}"
V = "/api/t/{tenant}/releases/{name}/{version}"
INVALID = "链接已失效或无权访问，请向分享人索取新链接"


def summary(db, tenant, name):
    versions = []
    for r in db.execute(
        """SELECT version,status,manifest FROM releases
        WHERE tenant=? AND name=? ORDER BY created DESC""",
        (tenant, name),
    ):
        meta = json.loads(r["manifest"])
        args = (tenant, name, r["version"], time.time())
        link = db.execute(
            """SELECT id,expires_at,(SELECT count(*) FROM link_claims WHERE link_id=id AND revoked_at IS NULL) AS claims
            FROM release_links WHERE tenant=? AND name=? AND version=? AND revoked_at IS NULL AND expires_at>?""",
            args,
        ).fetchone()
        grants = db.execute(
            """SELECT g.id,consumer_tenant,label,status,expires_at FROM release_team_grants g
            JOIN tenants t ON t.id=g.consumer_tenant WHERE tenant=? AND name=? AND version=?
            AND (status='active' OR (status='pending' AND expires_at>?))""",
            args,
        )
        versions.append(
            dict(
                version=r["version"],
                status=r["status"],
                references=meta.get("references", []) if meta["type"] in COMPOSITES else [],
                link=dict(link) if link else None,
                grants=list(map(dict, grants)),
            )
        )
    return versions


def available(db, tenant, name, version):
    if (
        not access.sharing()
        or not db.execute(
            """SELECT 1 FROM releases WHERE tenant=? AND name=? AND version=?
        AND status='published' AND NOT EXISTS(SELECT 1 FROM plugin_hides WHERE tenant=? AND name=?)""",
            (tenant, name, version, tenant, name),
        ).fetchone()
    ):
        raise HTTPException(404, INVALID)
    return access.policy(db, tenant, name)


def register(app, database, actor, role, log, rate, field, token_hash, origin, version_key):
    def owner(db, request, tenant, name, body=None):
        user = actor(db, request, web=True)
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

    @app.get(P + "/access")
    def panel(request: Request, tenant: str, name: str):
        with database(write=True) as db:
            user, row = owner(db, request, tenant, name)
            return dict(row) | dict(
                versions=summary(db, tenant, name),
                sharing=access.sharing(),
                hidden=bool(
                    db.execute("SELECT 1 FROM plugin_hides WHERE tenant=? AND name=?", (tenant, name)).fetchone()
                ),
                maintainers=[
                    r[0]
                    for r in db.execute(
                        "SELECT user FROM plugin_maintainers WHERE tenant=? AND name=? AND user NOT IN (SELECT user FROM disabled_users)",
                        (tenant, name),
                    )
                ],
            )

    @app.get(V + "/shares")
    def shares(request: Request, tenant: str, name: str, version: str):
        data = panel(request, tenant, name)
        for v in data["versions"]:
            if v["version"] == version:
                return v | {"revision": data["revision"]}
        raise HTTPException(404)

    @app.put(P + "/access")
    def scope_change(request: Request, tenant: str, name: str, body: dict):
        with database(write=True) as db:
            user, row = owner(db, request, tenant, name, body)
            scope = field(body, "scope")
            scopes = ["restricted", "team", "platform"]
            revoke = body.get("revoke_all", False)
            if scope not in scopes or type(revoke) != bool:
                raise HTTPException(422)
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

    @app.post(V + "/links")
    def link(request: Request, tenant: str, name: str, version: str, body: dict):
        with database(write=True) as db:
            user, row = owner(db, request, tenant, name, body)
            rate(request, ("link", user), 30)
            if available(db, tenant, name, version)["scope"] == "platform":
                raise HTTPException(409, "平台公开时请复制普通地址")
            days = body.get("days", 7)
            if type(days) != int or days not in (1, 7, 30):
                raise HTTPException(422)
            now = time.time()
            coords = tenant, name, version
            current = db.execute(
                """SELECT id FROM release_links WHERE tenant=? AND name=? AND version=?
                AND revoked_at IS NULL AND expires_at>?""",
                (*coords, now),
            ).fetchone()
            if (current[0] if current else None) != body.get("replace_id"):
                raise HTTPException(409, "链接已变化，请刷新")
            db.execute(
                "UPDATE release_links SET revoked_at=? WHERE tenant=? AND name=? AND version=? AND revoked_at IS NULL",
                (now, *coords),
            )
            token = secrets.token_urlsafe(32)
            expires = now + days * 86400
            id = db.execute(
                "INSERT INTO release_links VALUES(NULL,?,?,?,?,?,NULL,?,?)",
                (*coords, token_hash(token), expires, user, now),
            ).lastrowid
            log(
                db,
                tenant,
                user,
                "reset_link" if current else "link",
                json.dumps([name, version, id, body.get("replace_id")]),
            )
            return dict(id=id, token=token, expires_at=expires, revision=access.bump(db, tenant, name, user))

    @app.post(V + "/links/{id}/revoke")
    def revoke(request: Request, tenant: str, name: str, version: str, id: int, body: dict):
        with database(write=True) as db:
            user, _ = owner(db, request, tenant, name, body)
            if not db.execute(
                """UPDATE release_links SET revoked_at=? WHERE tenant=? AND name=? AND version=?
                    AND id=? AND revoked_at IS NULL AND expires_at>?""",
                (time.time(), tenant, name, version, id, time.time()),
            ).rowcount:
                raise HTTPException(409, "链接已失效")
            log(db, tenant, user, "revoke_link", json.dumps([name, version, id]))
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
                """SELECT id,tenant,name,version,expires_at,json_extract(manifest,'$.title') AS title
                FROM release_links JOIN releases USING(tenant,name,version) WHERE token_hash=? AND revoked_at IS NULL AND expires_at>?""",
                (hashed, time.time()),
            ).fetchone()
            if not row:
                raise HTTPException(404, INVALID)
            available(db, row["tenant"], row["name"], row["version"])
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
        request: Request, tenant: str, name: str, q: str = "", offset: int = 0, limit: int = 50, version: str = ""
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
            refs = next((v["references"] for v in summary(db, tenant, name) if v["version"] == version), [])
            for r in rows:
                r["uncovered"] = sum(
                    not db.execute(
                        """SELECT 1 FROM releases JOIN plugin_access USING(tenant,name)
                    WHERE tenant=? AND name=? AND version=? AND status='published' AND (scope='platform' OR EXISTS
                    (SELECT 1 FROM release_team_grants g WHERE g.tenant=releases.tenant AND g.name=releases.name
                    AND g.version=releases.version AND g.consumer_tenant=? AND g.status='active'))""",
                        (tenant, *ref.split("@"), r["id"]),
                    ).fetchone()
                    for ref in refs
                )
            return rows

    @app.post(V + "/team-grants/batch")
    def batch(request: Request, tenant: str, name: str, version: str, body: dict):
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
            if invite and available(db, tenant, name, version)["scope"] == "platform":
                raise HTTPException(409, "请先调整范围")
            created, unchanged = [], []
            coords = tenant, name, version
            now = time.time()
            db.execute(
                """UPDATE release_team_grants SET status='expired' WHERE tenant=? AND name=? AND version=?
                AND status='pending' AND expires_at<=?""",
                (*coords, now),
            )
            for target in ids:
                if not invite:
                    where = "tenant=? AND name=? AND version=? AND id=?"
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
                    """SELECT status FROM release_team_grants WHERE tenant=? AND name=? AND version=? AND consumer_tenant=?
                    AND status IN ('active','pending')""",
                    (*coords, target),
                ).fetchone()
                if old:
                    unchanged.append(dict(target_id=target, status=old[0]))
                    continue
                id = db.execute(
                    """INSERT INTO release_team_grants VALUES(NULL,?,?,?,?,'pending',?,?,NULL,NULL,NULL)""",
                    (*coords, target, user, now + 604800),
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
            return list(
                map(
                    dict,
                    db.execute(
                        """SELECT g.id,tenant,name,version,g.status,g.expires_at,
                json_extract(manifest,'$.title') AS title,json_extract(manifest,'$.type') AS type,
                json_extract(manifest,'$.permissions') AS permissions,json_extract(descriptor,'$.sha256') AS sha256
                FROM release_team_grants g JOIN releases r USING(tenant,name,version)
                WHERE consumer_tenant=? AND (g.status='active' OR (g.status='pending' AND expires_at>?))""",
                        (tenant, time.time()),
                    ),
                )
            )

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
                available(db, row["tenant"], row["name"], row["version"])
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
    ):
        if offset < 0 or not 1 <= limit <= 100:
            raise HTTPException(422)
        view = request.url.path.split("/")[-1]
        with database(write=True) as db:
            user = actor(db, request)
            if consumer:
                role(db, consumer, user)
            rate(request, ("discovery", user), 240)
            groups = {}
            rows = db.execute(
                """SELECT r.tenant,r.name,r.version,r.status,r.created,r.manifest,a.scope,o.owner,m.role,p.user AS maintainer,
                    json_array_length(descriptor,'$.files') AS fileCount FROM releases r JOIN plugin_access a USING(tenant,name)
                    JOIN plugin_owners o USING(tenant,name) LEFT JOIN members m ON m.tenant=r.tenant AND m.user=?
                    LEFT JOIN plugin_maintainers p ON p.tenant=r.tenant AND p.name=r.name AND p.user=m.user
                    WHERE (?='' OR r.tenant=?) AND (r.status='published' OR ?='resources')""",
                (user, source, source, view),
            )
            for r in sorted(
                rows, key=lambda r: (r["status"] == "published", version_key(r["version"])), reverse=True
            ):
                t, n, v = r["tenant"], r["name"], r["version"]
                owned = r["owner"] == user and r["role"] in ("admin", "publisher")
                maintained = bool(r["maintainer"])
                routes = access.paths(db, t, n, v, user)
                if view == "resources":
                    if not (owned or maintained):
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
                if (not kind or i["manifest"]["type"] == kind)
                and q.strip().casefold()
                in " ".join(i["manifest"][k] for k in ("name", "title", "description")).casefold()
            ]
            items.sort(
                key=lambda i: (-i["submittedAt"] if order == "recent" else 0, i["manifest"]["name"], i["tenant"])
            )
            return items[offset : offset + limit]
