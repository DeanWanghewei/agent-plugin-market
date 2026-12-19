"""Personal library and live notifications. Stored preferences never grant resource access."""
import time

from fastapi import HTTPException, Request

from . import access


def migrate(db):
    db.execute("""CREATE TABLE IF NOT EXISTS resource_activity (
        user TEXT REFERENCES users(name), tenant TEXT, name TEXT, viewed_at REAL,
        starred INTEGER NOT NULL DEFAULT 0, subscribed_version TEXT,
        PRIMARY KEY(user,tenant,name),
        FOREIGN KEY(tenant,name) REFERENCES plugin_owners(tenant,name))""")
    db.execute("CREATE INDEX IF NOT EXISTS personal_events ON events(user,tenant,name,at)")


def personal_filter(db, user, items, view):
    # Apply after authorization and before pagination. A management-only listing
    # may also contain hidden or unavailable resources, which have no access path.
    usable = [i for i in items if i["paths"]]
    if view == "shared":
        return [i for i in usable if any(p == "personal" or p.startswith("grant:") for p in i["paths"])]
    if view == "claimed":
        return [i for i in usable if "link" in i["paths"]]
    if view not in ("starred", "recent", "subscribed"):
        raise HTTPException(422, "未知的个人资源筛选条件")
    rows = db.execute("SELECT * FROM resource_activity WHERE user=?", (user,))
    saved = {(r["tenant"], r["name"]): r for r in rows}
    recent = {}
    if view == "recent":
        recent = {(t, n): at for t, n, at in db.execute("""
            SELECT tenant,name,max(at) FROM events WHERE user=?
            AND stage IN ('installed','updated','rolled_back','verified') GROUP BY tenant,name""", (user,))}
    result = []
    for item in usable:
        key = item["tenant"], item["manifest"]["name"]
        row = saved.get(key)
        if view == "recent":
            at = max(recent.get(key, 0), (row and row["viewed_at"]) or 0)
            if not at:
                continue
            item["lastUsedAt"] = at
        elif not row or not row["starred" if view == "starred" else "subscribed_version"]:
            continue
        result.append(item)
    return result


def pending_items(db, user, super_admin, now):
    for row in db.execute("""
        SELECT id,kind,tenant,applicant,created_at AS at FROM team_requests
        WHERE status='pending' AND ((kind='create' AND ?) OR (kind='join' AND tenant IN
            (SELECT tenant FROM members WHERE user=? AND role='admin')))""", (super_admin, user)):
        yield dict(row)
    if access.sharing():
        for row in db.execute("""
            SELECT g.id,g.tenant,g.name,g.consumer_tenant,g.expires_at FROM release_team_grants g
            JOIN members m ON m.tenant=g.consumer_tenant AND m.user=? AND m.role='admin'
            WHERE g.status='pending' AND g.expires_at>?""", (user, now)):
            yield dict(row, kind="invite")
    for row in db.execute("""
        SELECT r.tenant,r.name,r.version,r.created AS at,r.submitter FROM releases r
        JOIN plugin_owners o USING(tenant,name) JOIN members m ON m.tenant=r.tenant AND m.user=o.owner
        WHERE o.owner=? AND m.role IN ('admin','publisher') AND r.status='pending'""", (user,)):
        yield dict(row, kind="review")


def related_items(db, user, now, latest):
    for row in db.execute("""
        SELECT kind,tenant,status,coalesce(decided_at,created_at) AS at
        FROM team_requests WHERE applicant=? ORDER BY id DESC LIMIT 100""", (user,)):
        yield dict(row)
    for row in db.execute("""
        SELECT r.tenant,r.name,r.version,r.created AS at,r.status
        FROM releases r JOIN plugin_maintainers p USING(tenant,name)
        LEFT JOIN members m ON m.tenant=r.tenant AND m.user=p.user
        WHERE r.submitter=? AND p.user=? AND coalesce(m.role,'')<>'reviewer'
        AND r.status IN ('pending','published','rejected') ORDER BY r.created DESC LIMIT 100""", (user, user)):
        yield dict(row, kind="review")
    if not access.sharing():
        return
    for row in db.execute("""
        SELECT g.tenant,g.name,g.consumer_tenant,g.status,g.expires_at,
               coalesce(g.revoked_at,g.decided_at) AS at
        FROM release_team_grants g JOIN plugin_owners o USING(tenant,name)
        JOIN members m ON m.tenant=g.tenant AND m.user=o.owner
        WHERE o.owner=? AND m.role IN ('admin','publisher') ORDER BY g.id DESC LIMIT 100""", (user,)):
        item = dict(row, kind="invite")
        if item["status"] == "pending" and item["expires_at"] <= now:
            item["status"] = "expired"
        if item["status"] == "expired":
            item["at"] = item["expires_at"]
        yield item
    for row in db.execute("""
        SELECT tenant,name,created_at AS at FROM plugin_user_grants
        WHERE user=? ORDER BY created_at DESC LIMIT 100""", (user,)):
        t, n = row["tenant"], row["name"]
        release = latest(db, t, n)
        if release and "personal" in access.paths(db, t, n, release["version"], user):
            yield dict(row, kind="personal")


def subscription_updates(db, user, latest, version_key):
    for t, n, seen in db.execute("""
        SELECT tenant,name,subscribed_version FROM resource_activity
        WHERE user=? AND subscribed_version IS NOT NULL""", (user,)):
        release = latest(db, t, n)
        if release and version_key(release["version"]) > version_key(seen):
            if access.paths(db, t, n, release["version"], user):
                yield dict(kind="update", tenant=t, name=n, version=release["version"], at=release["created"])


def register(app, database, actor, admins, version_key):
    def latest(db, tenant, name):
        rows = db.execute("""SELECT version,created FROM releases
            WHERE tenant=? AND name=? AND status='published'""", (tenant, name))
        return max(rows, key=lambda r: version_key(r["version"]), default=None)

    @app.get("/api/me/activity")
    def messages(request: Request, summary: bool = False):
        with database(write=True) as db:
            user = actor(db, request, web=True)
            now = time.time()
            pending = list(pending_items(db, user, user in admins, now))
            system = list(subscription_updates(db, user, latest, version_key))
            if summary:
                return dict(pending=len(pending), updates=len(system))
            related = list(related_items(db, user, now, latest))
            for items in (pending, related, system):
                items.sort(key=lambda row: row.get("at") or 0, reverse=True)
            return dict(pending=pending, related=related[:100], system=system)

    @app.put("/api/t/{tenant}/plugins/{name}/activity")
    def change(request: Request, tenant: str, name: str, body: dict):
        with database(write=True) as db:
            user = actor(db, request, web=True)
            if body.get("account") != user:
                raise HTTPException(409, "登录账号已变化，请刷新后重试")
            actions = set(body) - {"account"}
            if len(actions) != 1 or not actions <= {"viewed", "starred", "subscribed"}:
                raise HTTPException(422, "请选择一项个人操作")
            action = actions.pop()
            value = body[action]
            if (action == "viewed" and not isinstance(value, str)) or (action != "viewed" and type(value) != bool):
                raise HTTPException(422, "请检查个人操作参数")
            release = latest(db, tenant, name)
            if not release or not access.paths(db, tenant, name, value if action == "viewed" else release["version"], user):
                raise HTTPException(404, "资源不可用")
            key = user, tenant, name
            db.execute("INSERT OR IGNORE INTO resource_activity(user,tenant,name) VALUES(?,?,?)", key)
            where = " WHERE user=? AND tenant=? AND name=?"
            if action == "viewed":
                db.execute("UPDATE resource_activity SET viewed_at=?" + where, (time.time(), *key))
                if value == release["version"]:
                    db.execute("UPDATE resource_activity SET subscribed_version=?" + where +
                               " AND subscribed_version IS NOT NULL", (value, *key))
            elif action == "starred":
                db.execute("UPDATE resource_activity SET starred=?" + where, (value, *key))
            else:
                baseline = release["version"] if value else None
                db.execute("UPDATE resource_activity SET subscribed_version=?" + where, (baseline, *key))
            state = db.execute("SELECT starred,subscribed_version FROM resource_activity" + where, key).fetchone()
            return dict(starred=bool(state["starred"]), subscribed=state["subscribed_version"] is not None)
