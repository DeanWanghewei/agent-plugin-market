"""Team directory, membership requests and platform account lifecycle."""
import json
import time
from fastapi import HTTPException, Request
from . import access
from .package import SLUG, TEAM_HINT


def team_slug(body, key):
    value = body.get(key)
    if not isinstance(value, str) or len(value) > 50 or not SLUG.fullmatch(value.strip()):
        raise HTTPException(422, TEAM_HINT)
    return value.strip()


def register(app, database, actor, role, log, rate, field, admins):
    def require_admin(user):
        if user not in admins:
            raise HTTPException(403)

    @app.get("/api/teams")
    def directory(request: Request, purpose: str = "join", q: str = ""):
        if purpose != "join":
            raise HTTPException(422)
        with database() as db:
            user = actor(db, request, web=True)
            rate(request, ("directory", user), 90)
            return [
                dict(r)
                for r in db.execute(
                    """SELECT id,label FROM tenants JOIN team_settings ON tenant=id
                WHERE allow_join_requests ORDER BY id"""
                )
                if q.casefold() in " ".join(r).casefold()
            ]

    @app.get("/api/t/{tenant}/settings")
    @app.put("/api/t/{tenant}/settings")
    def settings(request: Request, tenant: str, body: dict | None = None):
        with database(write=True) as db:
            user = actor(db, request, web=True)
            role(db, tenant, user, ("admin",))
            if request.method == "PUT":
                body = body or {}
                access.check_revision(
                    db.execute("SELECT revision FROM team_settings WHERE tenant=?", (tenant,)).fetchone(),
                    body.get("revision"),
                )
                join, invite = body.get("allow_join_requests"), body.get("accept_invitations")
                description = body.get("description", "")
                if not isinstance(description, str) or len(description) > 500:
                    raise HTTPException(422, "团队简介最多 500 个字符")
                if type(join) != bool or type(invite) != bool:
                    raise HTTPException(422)
                if "label" in body:
                    db.execute("UPDATE tenants SET label=? WHERE id=?", (field(body, "label"), tenant))
                db.execute(
                    """UPDATE team_settings SET allow_join_requests=?,accept_invitations=?,description=?,
                    revision=revision+1 WHERE tenant=?""",
                    (join, invite, description, tenant),
                )
                if not invite:
                    access.close_grants(db, "consumer_tenant=? AND status='pending'", (tenant,), user)
                log(db, tenant, user, "settings", json.dumps([join, invite]))
            return dict(
                db.execute(
                    "SELECT s.*,label FROM team_settings s JOIN tenants ON id=tenant WHERE tenant=?", (tenant,)
                ).fetchone()
            )

    @app.post("/api/t/{tenant}/leave")
    def leave(request: Request, tenant: str):
        with database(write=True) as db:
            user = actor(db, request, web=True)
            role(db, tenant, user)
            access.check_member(db, tenant, user, "remove")
            access.maintenance_change(db, tenant, user, user)
            db.execute("DELETE FROM members WHERE tenant=? AND user=?", (tenant, user))
            log(db, tenant, user, "leave", user)
            return {"ok": True}

    @app.post("/api/team-requests")
    @app.post("/api/t/{tenant}/join-requests")
    def apply(request: Request, body: dict, tenant: str | None = None):
        with database(write=True) as db:
            user = actor(db, request, web=True)
            rate(request, ("apply", user), 30)
            if tenant is None:
                kind, tenant, label, reason = (
                    "create",
                    team_slug(body, "requested_slug"),
                    field(body, "label"),
                    field(body, "purpose", 500),
                )
                if db.execute("SELECT 1 FROM tenants WHERE id=?", (tenant,)).fetchone():
                    raise HTTPException(409, "团队标识已存在")
            else:
                kind, reason = "join", field(body, "reason", 500)
                row = db.execute(
                    "SELECT label FROM tenants JOIN team_settings ON tenant=id WHERE id=? AND allow_join_requests",
                    (tenant,),
                ).fetchone()
                if not row:
                    raise HTTPException(404)
                if db.execute("SELECT 1 FROM members WHERE tenant=? AND user=?", (tenant, user)).fetchone():
                    raise HTTPException(409, "已经加入团队")
                label = row[0]
            db.execute(
                """INSERT OR IGNORE INTO team_requests(kind,tenant,label,applicant,reason,created_at)
                VALUES(?,?,?,?,?,?)""",
                (kind, tenant, label, user, reason, time.time()),
            )
            return dict(
                db.execute(
                    "SELECT * FROM team_requests WHERE kind=? AND tenant=? AND applicant=? AND status='pending'",
                    (kind, tenant, user),
                ).fetchone()
            )

    @app.get("/api/me/team-requests")
    def mine(request: Request):
        with database() as db:
            return [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM team_requests WHERE applicant=? ORDER BY id DESC",
                    (actor(db, request, web=True),),
                )
            ]

    @app.get("/api/admin/team-requests")
    @app.get("/api/t/{tenant}/join-requests")
    def pending(request: Request, tenant: str | None = None):
        with database() as db:
            user = actor(db, request, web=True)
            if tenant is None:
                require_admin(user)
            else:
                role(db, tenant, user, ("admin",))
            return [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM team_requests WHERE kind=? AND status='pending' AND (? IS NULL OR tenant=?)",
                    ("join" if tenant else "create", tenant, tenant),
                )
            ]

    def decide(request, id, tenant, body):
        with database(write=True) as db:
            user = actor(db, request, web=True)
            row = db.execute("SELECT * FROM team_requests WHERE id=? AND status='pending'", (id,)).fetchone()
            if not row or (row["tenant"] if row["kind"] == "join" else None) != tenant:
                raise HTTPException(409, "申请已变化")
            applicant = row["applicant"]
            reason = ""
            if body is None:
                if applicant != user:
                    raise HTTPException(403)
                status = "cancelled"
            else:
                if tenant:
                    role(db, tenant, user, ("admin",))
                else:
                    require_admin(user)
                decision = field(body, "decision")
                if decision == "reject":
                    status, reason = "rejected", field(body, "reason", 500)
                elif decision == "approve":
                    status = "approved"
                    if not access.enabled(db, applicant):
                        raise HTTPException(409, "账号已停用")
                    if (
                        not tenant
                        and not db.execute(
                            "INSERT OR IGNORE INTO tenants VALUES(?,?)", (row["tenant"], row["label"])
                        ).rowcount
                    ):
                        raise HTTPException(409, "团队标识已存在")
                    if not db.execute(
                        "INSERT OR IGNORE INTO members VALUES(?,?,?)",
                        (row["tenant"], applicant, "member" if tenant else "admin"),
                    ).rowcount:
                        raise HTTPException(409, "成员已存在")
                else:
                    raise HTTPException(422)
            db.execute(
                "UPDATE team_requests SET status=?,decided_by=?,decision_reason=?,decided_at=? WHERE id=?",
                (status, user, reason, time.time(), id),
            )
            log(db, row["tenant"], user, "request:" + status, str(id))
            return {"status": status}

    @app.post("/api/team-requests/{id}/cancel")
    @app.post("/api/t/{tenant}/join-requests/{id}/cancel")
    def cancel(request: Request, id: int, tenant: str | None = None):
        return decide(request, id, tenant, None)

    @app.post("/api/admin/team-requests/{id}/decision")
    @app.post("/api/t/{tenant}/join-requests/{id}/decision")
    def decision(request: Request, id: int, body: dict, tenant: str | None = None):
        return decide(request, id, tenant, body)

    @app.get("/api/admin/users")
    def users(request: Request):
        with database() as db:
            require_admin(actor(db, request, web=True))
            return [
                dict(r)
                for r in db.execute(
                    """SELECT name,label,disabled_at,group_concat(tenant||'/'||role) AS roles
                FROM users LEFT JOIN disabled_users d ON name=d.user LEFT JOIN members m ON m.user=name GROUP BY name"""
                )
            ]

    @app.put("/api/admin/users/{user}/status")
    def status(request: Request, user: str, body: dict):
        with database(write=True) as db:
            operator = actor(db, request, web=True)
            require_admin(operator)
            disabled, reason = body.get("disabled"), field(body, "reason", 500)
            if type(disabled) != bool or user == operator:
                raise HTTPException(422, "不能操作自己的账号或状态无效")
            if not db.execute("SELECT 1 FROM users WHERE name=?", (user,)).fetchone():
                raise HTTPException(404)
            if disabled != access.enabled(db, user):
                raise HTTPException(409, "账号状态已改变")
            for row in db.execute("SELECT tenant FROM members WHERE user=?", (user,)):
                access.maintenance_change(db, row["tenant"], user, operator)
            if disabled:
                for row in db.execute("SELECT tenant,name FROM plugin_user_grants WHERE user=?", (user,)).fetchall():
                    access.revoke_personal(db, row["tenant"], row["name"], user, operator)
                    access.bump(db, row["tenant"], row["name"], operator)
                for row in db.execute(
                    """SELECT DISTINCT tenant,name FROM release_links l JOIN link_claims c ON c.link_id=l.id
                    WHERE c.user=? AND c.revoked_at IS NULL AND l.revoked_at IS NULL AND l.expires_at>?""",
                    (user, time.time()),
                ):
                    access.bump(db, row["tenant"], row["name"], operator)
                db.execute("INSERT INTO disabled_users VALUES(?,?,?,?)", (user, time.time(), operator, reason))
                db.execute("DELETE FROM sessions WHERE user=?", (user,))
                db.execute("DELETE FROM devices WHERE user=?", (user,))
                db.execute(
                    "UPDATE link_claims SET revoked_at=? WHERE user=? AND revoked_at IS NULL", (time.time(), user)
                )
            else:
                db.execute("DELETE FROM disabled_users WHERE user=?", (user,))
            log(db, "", operator, "disable" if disabled else "enable", json.dumps([user, reason]))
            return {"disabled": disabled}
