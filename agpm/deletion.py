"""Owner-only removal of market data. Local installations are independent."""
from fastapi import HTTPException, Request

from . import access


def migrate(db):
    # Never allow an old pinned reference to resolve to different content, even
    # if the service is rolled back. Keep no manifests, signatures or archives.
    db.executescript("""
        CREATE TABLE IF NOT EXISTS deleted_releases (
            tenant TEXT, name TEXT, version TEXT, kind TEXT, signed INTEGER, owner TEXT, revision INTEGER,
            PRIMARY KEY (tenant,name,version));
        CREATE TRIGGER IF NOT EXISTS prevent_version_reuse BEFORE INSERT ON releases
        WHEN EXISTS (SELECT 1 FROM deleted_releases
                     WHERE tenant=new.tenant AND name=new.name AND version=new.version)
        BEGIN SELECT RAISE(ABORT, 'deleted version'); END;
        CREATE TRIGGER IF NOT EXISTS prevent_revision_reset BEFORE INSERT ON plugin_access
        WHEN EXISTS (SELECT 1 FROM deleted_releases
                     WHERE tenant=new.tenant AND name=new.name AND revision>=new.revision)
        BEGIN SELECT RAISE(ABORT, 'deleted resource'); END;
    """)


def history(db, tenant, name):
    return db.execute("""SELECT version,kind,signed,revision FROM deleted_releases
                         WHERE tenant=? AND name=? ORDER BY revision DESC""", (tenant, name)).fetchall()


def register(app, database, actor, owner_role, hidden, log, version_key):
    def check_owner(db, request, tenant, name):
        user = actor(db, request, delete=True)
        owner_role(db, tenant, user)
        row = db.execute("SELECT owner FROM plugin_owners WHERE tenant=? AND name=?", (tenant, name)).fetchone()
        if not row:
            raise HTTPException(404, "资源不存在")
        if row["owner"] != user:
            raise HTTPException(403, "只有资源所有者可以删除")
        if hidden(db, tenant, name):
            raise HTTPException(409, "资源已被管理员隐藏，恢复后才能删除")
        return user, access.policy(db, tenant, name)

    @app.get("/api/t/{tenant}/plugins/{name}/deletion")
    def preview(tenant: str, name: str, request: Request):
        with database(write=True) as db:
            user, policy = check_owner(db, request, tenant, name)
            rows = db.execute("SELECT version,status FROM releases WHERE tenant=? AND name=?", (tenant, name))
            versions = sorted(map(dict, rows), key=lambda r: version_key(r["version"]), reverse=True)
            return dict(owner=user, revision=policy["revision"], versions=versions)

    def remove(tenant, name, version, request, body):
        coords = tenant, name
        target = f"{tenant}/{name}" + (f"@{version}" if version is not None else "")
        with database(write=True) as db:
            user, policy = check_owner(db, request, tenant, name)
            access.check_revision(policy, body.get("revision"))
            if body.get("confirm") != target or body.get("owner") != user:
                raise HTTPException(409, "请重新核对所有者和删除目标")
            where = "tenant=? AND name=?"
            args = coords
            if version is None:
                access.terminate(db, tenant, name, user)
                db.execute("""DELETE FROM link_claims WHERE link_id IN
                              (SELECT id FROM release_links WHERE tenant=? AND name=?)""", coords)
                db.execute("DELETE FROM release_links WHERE tenant=? AND name=?", coords)
                # Keep closed invitation IDs so a stale decision cannot accept a new invitation.
                db.execute("UPDATE release_team_grants SET name=NULL,version=NULL WHERE tenant=? AND name=?", coords)
                for table in ("comments", "resource_activity", "plugin_tags", "plugin_maintainers"):
                    db.execute(f"DELETE FROM {table} WHERE tenant=? AND name=?", coords)
            else:
                if not db.execute("SELECT 1 FROM releases WHERE tenant=? AND name=? AND version=?",
                                  (*coords, version)).fetchone():
                    raise HTTPException(404, "版本不存在")
                if not db.execute("SELECT 1 FROM releases WHERE tenant=? AND name=? AND version<>?",
                                  (*coords, version)).fetchone():
                    raise HTTPException(409, "这是最后一个版本，请明确选择删除整个资源")
                where += " AND version=?"
                args = (*coords, version)

            revision = access.bump(db, tenant, name, user)
            if version is not None:
                # Legacy foreign keys point at the version used to open a resource-wide
                # share. Detach that optional coordinate without changing the audience.
                for table in ("release_links", "release_team_grants"):
                    db.execute(f"UPDATE {table} SET version=NULL WHERE {where}", args)
            db.execute(f"""INSERT INTO deleted_releases
                           SELECT tenant,name,version,json_extract(descriptor,'$.manifest.type'),signature<>'',?,?
                           FROM releases WHERE {where}""",
                       (user, revision, *args))
            count = db.execute(f"DELETE FROM releases WHERE {where}", args).rowcount
            if version is None:
                db.execute("DELETE FROM plugin_access WHERE tenant=? AND name=?", coords)
                db.execute("DELETE FROM plugin_owners WHERE tenant=? AND name=?", coords)
            log(db, tenant, user, "delete_plugin" if version is None else "delete_version", target)
            return dict(deleted=target, count=count)

    @app.delete("/api/t/{tenant}/plugins/{name}")
    def delete_plugin(tenant: str, name: str, request: Request, body: dict):
        return remove(tenant, name, None, request, body)

    @app.delete("/api/t/{tenant}/releases/{name}/{version}")
    def delete_version(tenant: str, name: str, version: str, request: Request, body: dict):
        return remove(tenant, name, version, request, body)
