"""Resource grants and version-specific distribution, evaluated inside the caller's transaction."""
import base64
import json
import os
import time

from cryptography.exceptions import InvalidSignature
from fastapi import HTTPException

from .package import canonical


def migrate(db):
    db.executescript(
        """
    CREATE TABLE IF NOT EXISTS disabled_users(user TEXT PRIMARY KEY REFERENCES users(name), disabled_at REAL, operator TEXT, reason TEXT);
    CREATE TABLE IF NOT EXISTS team_settings(tenant TEXT PRIMARY KEY REFERENCES tenants(id), allow_join_requests INTEGER DEFAULT 0,
        accept_invitations INTEGER DEFAULT 0, description TEXT DEFAULT '', revision INTEGER DEFAULT 1);
    CREATE TRIGGER IF NOT EXISTS init_team AFTER INSERT ON tenants BEGIN
        INSERT INTO team_settings(tenant) VALUES(new.id);
    END;
    INSERT OR IGNORE INTO team_settings(tenant) SELECT id FROM tenants;
    CREATE TABLE IF NOT EXISTS team_requests(id INTEGER PRIMARY KEY, kind TEXT, tenant TEXT, label TEXT,
        applicant TEXT REFERENCES users(name), reason TEXT, status TEXT DEFAULT 'pending', created_at REAL,
        decided_by TEXT, decision_reason TEXT, decided_at REAL);
    CREATE UNIQUE INDEX IF NOT EXISTS open_request ON team_requests(kind,tenant,applicant) WHERE status='pending';
    CREATE TABLE IF NOT EXISTS plugin_access(tenant TEXT, name TEXT, scope TEXT NOT NULL CHECK(scope IN ('platform','team','restricted')),
        revision INTEGER DEFAULT 1, updated_by TEXT, updated_at REAL, PRIMARY KEY(tenant,name),
        FOREIGN KEY(tenant,name) REFERENCES plugin_owners(tenant,name));
    CREATE TABLE IF NOT EXISTS release_links(id INTEGER PRIMARY KEY, tenant TEXT,name TEXT,version TEXT,
        token_hash TEXT UNIQUE, expires_at REAL, revoked_at REAL, created_by TEXT,created_at REAL,
        FOREIGN KEY(tenant,name,version) REFERENCES releases(tenant,name,version));
    CREATE UNIQUE INDEX IF NOT EXISTS live_link ON release_links(tenant,name,version) WHERE revoked_at IS NULL;
    CREATE TABLE IF NOT EXISTS link_claims(link_id INTEGER REFERENCES release_links(id), user TEXT REFERENCES users(name),
        claimed_at REAL,revoked_at REAL,PRIMARY KEY(link_id,user));
    CREATE INDEX IF NOT EXISTS claims_user ON link_claims(user);
    CREATE TABLE IF NOT EXISTS share_resumes(resume_hash TEXT PRIMARY KEY, token_hash TEXT, expires_at REAL);
    CREATE TABLE IF NOT EXISTS release_team_grants(id INTEGER PRIMARY KEY, tenant TEXT,name TEXT,version TEXT,
        consumer_tenant TEXT REFERENCES tenants(id), status TEXT, invited_by TEXT, expires_at REAL, decided_by TEXT,
        decided_at REAL, revoked_at REAL, FOREIGN KEY(tenant,name,version) REFERENCES releases(tenant,name,version));
    CREATE UNIQUE INDEX IF NOT EXISTS live_grant ON release_team_grants(tenant,name,version,consumer_tenant)
        WHERE status IN ('pending','active');
    CREATE INDEX IF NOT EXISTS grant_inbox ON release_team_grants(consumer_tenant,status);
    CREATE TABLE IF NOT EXISTS plugin_user_grants (
        tenant TEXT, name TEXT, user TEXT REFERENCES users(name), created_by TEXT, created_at REAL,
        PRIMARY KEY(tenant,name,user), FOREIGN KEY(tenant,name) REFERENCES plugin_owners(tenant,name));
    CREATE INDEX IF NOT EXISTS personal_grants ON plugin_user_grants(user);
    """
    )


def migrate_maintainers(db):
    # Called under BEGIN IMMEDIATE. SQLite requires a table rebuild to change the FK.
    legacy = any(row["table"] == "members" for row in db.execute("PRAGMA foreign_key_list(plugin_maintainers)"))
    if legacy:
        db.execute("ALTER TABLE plugin_maintainers RENAME TO old_maintainers")
    db.execute("""CREATE TABLE IF NOT EXISTS plugin_maintainers (
        tenant TEXT, name TEXT, user TEXT REFERENCES users(name), PRIMARY KEY (tenant,name,user),
        FOREIGN KEY (tenant,name) REFERENCES plugin_owners(tenant,name))""")
    if legacy:
        db.execute("INSERT INTO plugin_maintainers SELECT tenant,name,user FROM old_maintainers")
        db.execute("DROP TABLE old_maintainers")
    # Preserve revocation on leave and administrator removal, including for older servers.
    db.execute("""CREATE TRIGGER IF NOT EXISTS revoke_maintainers_on_leave AFTER DELETE ON members BEGIN
        DELETE FROM plugin_maintainers WHERE tenant=old.tenant AND user=old.user;
    END""")


def backfill(db):
    if db.execute("INSERT OR IGNORE INTO settings VALUES('access-v1',1)").rowcount:
        db.execute(
            "INSERT OR IGNORE INTO plugin_access(tenant,name,scope) SELECT tenant,name,'team' FROM plugin_owners"
        )

    # Keep old version coordinates as provenance. An accepted grant wins over
    # pending invitations, otherwise retain the invitation with the latest expiry.
    now = time.time()
    duplicates = db.execute(
        """SELECT id FROM (
            SELECT id, row_number() OVER (
                PARTITION BY tenant,name,consumer_tenant
                ORDER BY (status='active') DESC, expires_at DESC, id DESC
            ) AS position FROM release_team_grants
            WHERE status='active' OR (status='pending' AND expires_at>?)
        ) WHERE position>1""", (now,)
    ).fetchall()
    for row in duplicates:
        close_grants(db, "id=?", (row["id"],), "system")


def enabled(db, user):
    return not db.execute("SELECT 1 FROM disabled_users WHERE user=?", (user,)).fetchone()


def check_member(db, tenant, user, new_role):
    if (
        new_role not in ("admin", "publisher")
        and db.execute("SELECT 1 FROM plugin_owners WHERE tenant=? AND owner=?", (tenant, user)).fetchone()
    ):
        raise HTTPException(409, "请先转让名下资源")
    if new_role != "remove" and not enabled(db, user):
        raise HTTPException(409, "账号已停用")
    if (
        new_role != "admin"
        and db.execute(
            """SELECT 1 FROM members WHERE tenant=? AND user=? AND role='admin'
            AND NOT EXISTS(SELECT 1 FROM members WHERE tenant=? AND role='admin' AND user<>?
            AND user NOT IN (SELECT user FROM disabled_users))""",
            (tenant, user, tenant, user),
        ).fetchone()
    ):
        raise HTTPException(409, "请先补充团队管理员")
    if new_role != "remove":
        db.execute(
            """UPDATE team_requests SET status='approved',decided_at=? WHERE kind='join'
            AND tenant=? AND applicant=? AND status='pending'""",
            (time.time(), tenant, user),
        )


def policy(db, tenant, name):
    row = db.execute("SELECT * FROM plugin_access WHERE tenant=? AND name=?", (tenant, name)).fetchone()
    if not row:
        raise HTTPException(404, "资源不可用")
    return row


def check_revision(row, revision):
    if type(revision) is not int or row["revision"] != revision:
        raise HTTPException(409, "范围、版本或授权已变化，请刷新并重新确认")


def bump(db, tenant, name, user):
    db.execute(
        "UPDATE plugin_access SET revision=revision+1,updated_by=?,updated_at=? WHERE tenant=? AND name=?",
        (user, time.time(), tenant, name),
    )
    return policy(db, tenant, name)["revision"]


def maintenance_change(db, tenant, user, operator):
    for r in db.execute("SELECT name FROM plugin_maintainers WHERE tenant=? AND user=?", (tenant, user)):
        bump(db, tenant, r["name"], operator)


def close_grants(db, where, args, user):
    for row in db.execute(
        "SELECT * FROM release_team_grants WHERE status IN ('active','pending') AND " + where, args
    ).fetchall():
        if row["status"] == "pending" and row["expires_at"] <= time.time():
            db.execute("UPDATE release_team_grants SET status='expired' WHERE id=?", (row["id"],))
            continue
        status = "revoked" if row["status"] == "active" else "cancelled"
        db.execute(
            "UPDATE release_team_grants SET status=?, revoked_at=? WHERE id=?", (status, time.time(), row["id"])
        )
        audit_grant(db, row, user, status)
        bump(db, row["tenant"], row["name"], user)


def audit_grant(db, row, user, status):
    target = json.dumps([row[k] for k in ("tenant", "name", "version", "consumer_tenant", "id")])
    for t in (row["tenant"], row["consumer_tenant"]):
        db.execute("INSERT INTO audit VALUES(?,?,?,?,?)", (t, user, "grant:" + status, target, time.time()))


def revoke_personal(db, tenant, name, recipient, operator):
    if not db.execute("DELETE FROM plugin_user_grants WHERE tenant=? AND name=? AND user=?",
                      (tenant, name, recipient)).rowcount:
        raise HTTPException(409, "个人授权已变化，请重新核对")
    db.execute("INSERT INTO audit VALUES(?,?,?,?,?)",
               (tenant, operator, "personal:revoke", json.dumps([name, recipient]), time.time()))


def terminate(db, tenant, name, user):
    where = "tenant=? AND name=?"
    args = (tenant, name)
    close_grants(db, where, args, user)
    for row in db.execute("SELECT user FROM plugin_user_grants WHERE " + where, args).fetchall():
        revoke_personal(db, tenant, name, row["user"], user)
    db.execute("UPDATE release_links SET revoked_at=? WHERE revoked_at IS NULL AND " + where, (time.time(), *args))


def sharing():
    return os.getenv("AGPM_SHARING", "1") != "0"


def paths(db, tenant, name, version, user, *, base=False, reference=False):
    row = db.execute(
        """SELECT a.scope,o.owner,m.role,p.user AS maintainer FROM plugin_access a
        JOIN plugin_owners o USING(tenant,name)
        LEFT JOIN members m ON m.tenant=a.tenant AND m.user=?
        LEFT JOIN plugin_maintainers p ON p.tenant=a.tenant AND p.name=a.name AND p.user=?
        WHERE a.tenant=? AND a.name=? AND NOT EXISTS(SELECT 1 FROM plugin_hides WHERE tenant=a.tenant AND name=a.name)
        AND EXISTS(SELECT 1 FROM releases WHERE tenant=a.tenant AND name=a.name AND version=? AND
            (status='published' OR (? AND status IN ('withdrawn','revoked'))))""",
        (user, user, tenant, name, version, reference),
    ).fetchone()
    if not row:
        return []
    result = []
    if row["owner"] == user and row["role"] in ("admin", "publisher"):
        result.append("owner")
    if row["maintainer"] and row["role"] != "reviewer":
        result.append("maintainer")
    if row["scope"] == "platform" and os.getenv("AGPM_PLATFORM_READ", "1") != "0":
        result.append("platform")
    if row["role"] and row["scope"] != "restricted":
        result.append("team")
    if not base and sharing():
        args = (tenant, name, user)
        if db.execute("SELECT 1 FROM plugin_user_grants WHERE tenant=? AND name=? AND user=?", args).fetchone():
            result.append("personal")
        result.extend(
            "grant:" + r[0]
            for r in db.execute(
                """SELECT consumer_tenant FROM release_team_grants g
            JOIN members m ON m.tenant=g.consumer_tenant WHERE g.tenant=? AND name=? AND m.user=?
            AND status='active' ORDER BY consumer_tenant""",
                args,
            )
        )
        if db.execute(
            """SELECT 1 FROM release_links l JOIN link_claims c ON c.link_id=l.id
            WHERE tenant=? AND name=? AND user=? AND expires_at>? AND l.revoked_at IS NULL
            AND c.revoked_at IS NULL""",
            (*args, time.time()),
        ).fetchone():
            result.append("link")
    return result


def internal(routes):
    return bool({"owner", "maintainer", "team"}.intersection(routes))


def verified_descriptor(item, key):
    coords = (item["tenant"], item["name"], item["version"])
    try:
        key.public_key().verify(base64.b64decode(item["signature"], validate=True), item["descriptor"].encode())
        data = json.loads(item["descriptor"])
        meta = data["manifest"]
        if (data["tenant"], meta["name"], meta["version"]) != coords or meta != json.loads(item["manifest"]):
            raise ValueError
        return data
    except (InvalidSignature, ValueError, KeyError, TypeError):
        raise HTTPException(409, "版本签名或坐标无效") from None


def distribution(db, item, user, key, action):
    coords = (item["tenant"], item["name"], item["version"])
    routes = paths(db, *coords, user)
    if not routes:
        raise HTTPException(404, "资源不可用")
    descriptor, signature = item["descriptor"], item["signature"]
    data = verified_descriptor(item, key)
    try:
        if not internal(routes):
            descriptor = canonical(
                {k: data[k] for k in ("tenant", "manifest", "sha256", "files")}
                | ({"releaseNotes": data["releaseNotes"]} if "releaseNotes" in data else {})
                | {"source": {"kind": "shared"}}
            ).decode()
            signature = base64.b64encode(key.sign(descriptor.encode())).decode()
    except (InvalidSignature, ValueError, KeyError, TypeError):
        raise HTTPException(409, "版本签名或坐标无效") from None
    db.execute(
        "INSERT INTO audit VALUES(?,?,?,?,?)",
        (coords[0], user, action, json.dumps([*coords, routes[0]]), time.time()),
    )
    return descriptor, signature, routes
