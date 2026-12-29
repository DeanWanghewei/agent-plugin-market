"""Single-node market API and same-origin web application."""
import base64
import io
from collections import defaultdict, deque
from contextlib import closing
from contextlib import contextmanager
import hmac
import json
import logging
import os
from pathlib import Path
import re
import secrets
import sqlite3
import subprocess
import time
from threading import Lock
from functools import lru_cache
import zipfile

from fastapi import FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.staticfiles import StaticFiles
from fastapi.responses import RedirectResponse
from . import __version__, updates, access, teams, sharing, activity, deletion
from .client_package import build_client
from .native import TARGETS, filename, read_client
from .release_compare import compare
from .signing import load_signing_key
from .auth import CredentialsRejected, ProviderUnavailable, providers

from .imports import candidates, remote_snapshot, select_folder, sync_dsh_manifest
from .package import COMPOSITES, DOCUMENTS, document_bundle, document_text
from .package import archive, MAX_ARCHIVE, canonical, digest, inspect_bundle, valid_agent, validate_name

ROOT = Path(os.getenv("AGPM_DATA", ".var")).resolve()
ROOT.mkdir(mode=0o700, exist_ok=True, parents=True)
DB = ROOT / "market.sqlite3"
ORIGIN = os.getenv("AGPM_ORIGIN", "http://127.0.0.1:8000").rstrip("/")
AUTH_REALM = os.getenv("AGPM_AUTH_REALM")
if AUTH_REALM is not None and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", AUTH_REALM):
    raise RuntimeError("Invalid AGPM_AUTH_REALM")
AUTH_PREFIX = AUTH_REALM + ":" if AUTH_REALM else ""
PASSWORDS, OAUTH = providers(ORIGIN)
ADMINS = {name.strip() for name in os.getenv("AGPM_SUPER_ADMINS", "").split(",") if name.strip()}
SOURCES = json.loads(os.getenv("AGPM_SOURCES", "{}"))
app = FastAPI(title="Agent Hub")
rate_windows = defaultdict(deque)
rate_lock = Lock()
SESSION_TTL = 30 * 86400


@contextmanager
def database(write=False):
    with closing(sqlite3.connect(DB, timeout=15)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        if write:
            db.execute("BEGIN IMMEDIATE")
        yield db


with database() as db:
    db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS users (name TEXT PRIMARY KEY, label TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS tenants (id TEXT PRIMARY KEY, label TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS members (
          tenant TEXT REFERENCES tenants(id), user TEXT REFERENCES users(name),
          role TEXT NOT NULL, PRIMARY KEY (tenant,user));
        CREATE TABLE IF NOT EXISTS sessions (
          hash TEXT PRIMARY KEY, user TEXT REFERENCES users(name), kind TEXT, expires REAL);
        CREATE TABLE IF NOT EXISTS devices (
          token TEXT PRIMARY KEY, code TEXT UNIQUE, name TEXT, expires REAL,
          user TEXT REFERENCES users(name), next_poll REAL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS releases (
          tenant TEXT REFERENCES tenants(id), name TEXT, version TEXT, manifest TEXT,
          descriptor TEXT, signature TEXT, artifact BLOB, submitter TEXT REFERENCES users(name),
          status TEXT, review_note TEXT DEFAULT '', created REAL, base_version TEXT,
          PRIMARY KEY (tenant,name,version));
        CREATE TABLE IF NOT EXISTS audit (
          tenant TEXT, actor TEXT, action TEXT, target TEXT, at REAL);
        CREATE TABLE IF NOT EXISTS events (
          tenant TEXT, user TEXT, id TEXT, name TEXT, version TEXT, agent TEXT,
          stage TEXT, reason TEXT, at REAL, PRIMARY KEY (tenant,user,id,stage));
        CREATE TABLE IF NOT EXISTS identities (
          provider TEXT, subject TEXT, user TEXT NOT NULL REFERENCES users(name),
          PRIMARY KEY (provider,subject));
        CREATE TABLE IF NOT EXISTS oauth_states (
          hash TEXT PRIMARY KEY, provider TEXT NOT NULL, device INTEGER NOT NULL, expires REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS plugin_owners (
          tenant TEXT REFERENCES tenants(id), name TEXT, owner TEXT NOT NULL REFERENCES users(name),
          PRIMARY KEY (tenant,name));
        CREATE TABLE IF NOT EXISTS plugin_tags (
          tenant TEXT, name TEXT, tags TEXT NOT NULL, PRIMARY KEY (tenant,name),
          FOREIGN KEY (tenant,name) REFERENCES plugin_owners(tenant,name));
        CREATE TABLE IF NOT EXISTS plugin_hides (
          tenant TEXT, name TEXT, reason TEXT NOT NULL, PRIMARY KEY (tenant,name),
          FOREIGN KEY (tenant,name) REFERENCES plugin_owners(tenant,name));
        CREATE TABLE IF NOT EXISTS comments (
          id INTEGER PRIMARY KEY AUTOINCREMENT, tenant TEXT, name TEXT,
          author TEXT NOT NULL REFERENCES users(name), body TEXT NOT NULL, created REAL NOT NULL,
          FOREIGN KEY (tenant,name) REFERENCES plugin_owners(tenant,name));
        CREATE INDEX IF NOT EXISTS comment_plugin ON comments(tenant,name,id);
        CREATE INDEX IF NOT EXISTS events_popularity ON events(tenant,stage,at,name,user);
        CREATE TABLE IF NOT EXISTS previews (
          tenant TEXT, user TEXT, token TEXT, origin TEXT, content BLOB, expires REAL,
          PRIMARY KEY (tenant,user));
        CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value BLOB);
    """)

    access.migrate(db)
    activity.migrate(db)
    deletion.migrate(db)

with database(write=True) as db:
    access.migrate_maintainers(db)
    if "can_push" not in {col["name"] for col in db.execute("PRAGMA table_info(devices)")}:
        db.execute("ALTER TABLE devices ADD COLUMN can_push INTEGER NOT NULL DEFAULT 0")
    for table, column, definition in (("releases", "base_version", "TEXT"),
                                      ("sessions", "label", "TEXT DEFAULT ''"),
                                      ("sessions", "can_delete", "INTEGER NOT NULL DEFAULT 0"),
                                      ("devices", "can_delete", "INTEGER NOT NULL DEFAULT 0"),
                                      ("devices", "manage_access", "INTEGER NOT NULL DEFAULT 0"),
                                      ("devices", "proof", "TEXT"),
                                      ("devices", "denied", "INTEGER DEFAULT 0")):
        if column not in {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
    db.execute("""INSERT OR IGNORE INTO plugin_owners
        SELECT tenant,name,submitter FROM (
          SELECT tenant,name,submitter,
                 row_number() OVER (PARTITION BY tenant,name ORDER BY created,version) AS position FROM releases
        ) WHERE position=1""")
    access.backfill(db)
    signing_key = load_signing_key(db, ROOT)


class BodyLimit:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in ("POST", "PUT", "DELETE"):
            return await self.app(scope, receive, send)
        upload = re.fullmatch(r"/api/t/[^/]+/(preview|(?:v2/)?(?:push|releases))", scope["path"])
        maximum = MAX_ARCHIVE + 262144 if upload else 65536
        length = dict(scope["headers"]).get(b"content-length")
        if length is not None and (not length.isdigit() or len(length) > 12 or int(length) > maximum):
            return await Response(status_code=413)(scope, receive, send)
        remaining = maximum

        async def limited():
            nonlocal remaining
            message = await receive()
            remaining -= len(message.get("body", b""))
            if remaining < 0:
                raise HTTPException(413, "请求体过大")
            return message

        await self.app(scope, limited, send)


app.add_middleware(BodyLimit)


@app.middleware("http")
async def request_policy(request, next_handler):
    root = updates.directory()
    if root and (root / "maintenance").exists() and request.url.path != "/api/health":
        return Response(status_code=503, headers={"Retry-After": "3"})
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get("origin") not in (None, ORIGIN):
        return Response(status_code=403)
    if (request.method not in ("GET", "HEAD", "OPTIONS") and request.cookies.get("agpm_session")
            and request.headers.get("origin") != ORIGIN):
        return Response(status_code=403)
    response = await next_handler(request)
    if getattr(request.state, "renew_cookie", False):
        session_cookie(response, request.cookies["agpm_session"])
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Content-Security-Policy"] = ("default-src 'self'; base-uri 'none'; frame-ancestors 'none'; "
                                                    "form-action 'self'")
    if request.url.path in ("/", "/index.html", "/market.js", "/dropdown.js", "/activity.js", "/compare.js", "/audience.js",
                            "/style.css", "/theme.js", "/guide.html", "/llms.txt"):
        response.headers["Cache-Control"] = "no-cache"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


def rate(request, action, limit):
    # Account limits apply across IP changes. Anonymous traffic shares the client IP.
    key = action if isinstance(action, tuple) else (request.client.host if request.client else "", action)
    with rate_lock:
        record_request(key, limit)


def record_request(bucket, limit):
    now = time.monotonic()
    if len(rate_windows) > 2000:
        for key in list(rate_windows):
            if now - rate_windows[key][-1] > 60:
                del rate_windows[key]
    history = rate_windows[bucket]
    while history and now - history[0] > 60:
        history.popleft()
    if len(history) >= limit:
        raise HTTPException(429, "操作过于频繁，请稍后重试")
    history.append(now)


def token_hash(token):
    # Namespace the stored key. Legacy servers only look up bare digests.
    return AUTH_PREFIX + digest(token.encode())


def issue(db, user, kind, label="", *, can_delete=False):
    if not access.enabled(db,user):
        raise HTTPException(403,"账号已停用")
    db.execute("DELETE FROM sessions WHERE expires<=?", (time.time(),))
    token = secrets.token_urlsafe(32)
    db.execute("INSERT INTO sessions(hash,user,kind,expires,label,can_delete) VALUES (?,?,?,?,?,?)",
               (token_hash(token), user, kind, time.time() + SESSION_TTL, label, can_delete))
    return token


DIRECT_PUBLISH = ("cli-release", "cli-release-access")


def actor(db, request, web=False, push=False, manage_access=False, delete=False):
    auth = request.headers.get("authorization", "")
    token = auth[7:] if auth.startswith("Bearer ") else request.cookies.get("agpm_session", "")
    row = db.execute("SELECT * FROM sessions WHERE hash=? AND expires>?", (token_hash(token), time.time())).fetchone()
    if not row or not access.enabled(db,row["user"]):
        raise HTTPException(401, "请登录")
    if web and row["kind"] != "web":
        raise HTTPException(403, "请使用浏览器")
    if delete and row["kind"] != "web" and (not row["can_delete"] or not auth.startswith("Bearer ")):
        raise HTTPException(403, "请运行 agpm login --delete 并授权设备")
    if manage_access and row["kind"] != "web" and (
            row["kind"] not in ("cli-access", "cli-release-access") or not auth.startswith("Bearer ")):
        raise HTTPException(403, "请运行 agpm login --manage-access 并授权设备")
    if push and (row["kind"] not in ("cli-publish", *DIRECT_PUBLISH) or not auth.startswith("Bearer ")):
        raise HTTPException(403, "请先运行 agpm login --publish 并授权设备")
    request.state.session_kind = row["kind"]
    # Avoid writing for every request during bursts. Never recreate a revoked session.
    now = time.time()
    if row["expires"] < now + SESSION_TTL - 60:
        renewed = db.execute("UPDATE sessions SET expires=? WHERE hash=? AND expires>? AND expires<?",
                             (now + SESSION_TTL, row["hash"], now, now + SESSION_TTL - 60))
        if renewed.rowcount and row["kind"] == "web" and not auth.startswith("Bearer "):
            request.state.renew_cookie = True
    return row["user"]


def role(db, tenant, user, allowed=None):
    member = db.execute("SELECT role FROM members WHERE tenant=? AND user=?", (tenant, user)).fetchone()
    if not member or (allowed and member["role"] not in allowed):
        raise HTTPException(404, "找不到资源或没有权限")
    return member["role"]


def log(db, tenant, user, action, target):
    db.execute("INSERT INTO audit VALUES (?,?,?,?,?)", (tenant, user, action, target, time.time()))


def field(body, name, limit=200):
    value = body.get(name)
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        label = {"label": "团队名称", "purpose": "用途", "reason": "理由", "note": "操作原因",
                 "username": "账号", "body": "评论"}.get(name)
        if label:
            raise HTTPException(422, f"请填写{label}，最多 {limit} 个字符，不能只填空格")
        raise HTTPException(422, f"请填写有效的 {name}")
    return value.strip()


def session_cookie(response, token):
    response.set_cookie("agpm_session", token, max_age=SESSION_TTL, httponly=True,
                        secure=ORIGIN.startswith("https:"), samesite="lax")


def web_session(identity, response):
    with database(write=True) as db:
        existing = db.execute("SELECT user FROM identities WHERE provider=? AND subject=?",
                              (identity.provider, identity.subject)).fetchone()
        user = existing["user"] if existing else identity.handle
        other = db.execute("SELECT 1 FROM identities WHERE user=?", (user,)).fetchone()
        if existing is None and other:
            raise HTTPException(409, "该账号标识已由其他认证方式使用")
        db.execute("INSERT INTO users VALUES (?,?) ON CONFLICT(name) DO UPDATE SET label=excluded.label",
                   (user, identity.label))
        if not existing:
            db.execute("INSERT INTO identities VALUES (?,?,?)", (identity.provider, identity.subject, user))
        token = issue(db, user, "web")
    session_cookie(response, token)
    return user


@app.get("/api/auth/providers")
def authentication_providers():
    return ([{"id": p.id, "label": p.label, "method": "password"} for p in PASSWORDS.values()]
            + [{"id": p.id, "label": p.label, "method": "oauth"} for p in OAUTH.values()])


@app.post("/api/login")
async def login(request: Request, response: Response, body: dict):
    rate(request, "login", 20)
    name, password = field(body, "username", 100), body.get("password")
    provider = PASSWORDS.get(body.get("provider") if isinstance(body.get("provider"), str) else "")
    if provider is None and "provider" not in body and len(PASSWORDS) == 1:
        provider = next(iter(PASSWORDS.values()))
    if provider is None:
        raise HTTPException(422, "该账号登录方式未启用")
    if not isinstance(password, str) or not 0 < len(password) <= 1024:
        raise HTTPException(401, "用户名或密码有误")
    try:
        identity = await provider.authenticate(name, password)
    except CredentialsRejected:
        raise HTTPException(401, "用户名或密码有误") from None
    except ProviderUnavailable:
        raise HTTPException(503, "身份服务暂不可用") from None
    return {"username": web_session(identity, response)}


def callback_url(provider):
    return f"{ORIGIN}/api/auth/{provider}/callback"


def oauth_state_hash(state, verifier):
    return token_hash(state + ":" + verifier if verifier else state)


@app.get("/api/auth/{provider}/start")
def oauth_start(provider: str, request: Request, device: bool = False):
    rate(request, "oauth_start", 20)
    adapter = OAUTH.get(provider)
    if not adapter:
        raise HTTPException(404)
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(32) if provider == "github" else ""
    redirect = callback_url(provider)
    url = (adapter.authorization_url(redirect, state, verifier) if verifier
           else adapter.authorization_url(redirect, state))
    with database(write=True) as db:
        db.execute("DELETE FROM oauth_states WHERE expires<=?", (time.time(),))
        db.execute("INSERT INTO oauth_states VALUES (?,?,?,?)",
                   (oauth_state_hash(state, verifier), provider, device, time.time() + 300))
    response = RedirectResponse(url, status_code=302)
    response.set_cookie("agpm_oauth_state", state, max_age=300, secure=True, httponly=True,
                        samesite="lax", path="/api/auth/")
    if verifier:
        response.set_cookie("agpm_github_verifier", verifier, max_age=300, secure=True, httponly=True,
                            samesite="lax", path="/api/auth/github/")
    return response


@app.get("/api/auth/{provider}/callback")
async def oauth_callback(provider: str, request: Request, state: str = "", code: str = ""):
    rate(request, "oauth_callback", 20)
    adapter = OAUTH.get(provider)
    if not adapter:
        raise HTTPException(404)
    cookie = request.cookies.get("agpm_oauth_state", "")
    verifier = request.cookies.get("agpm_github_verifier", "") if provider == "github" else ""
    if (not re.fullmatch(r"[a-zA-Z0-9_-]{43}", state) or not hmac.compare_digest(state.encode(), cookie.encode())
            or (provider == "github" and not re.fullmatch(r"[a-zA-Z0-9_-]{43}", verifier))):
        raise HTTPException(400, "登录请求已失效，请重新发起登录")
    with database(write=True) as db:
        row = db.execute("DELETE FROM oauth_states WHERE hash=? AND provider=? AND expires>? RETURNING device",
                         (oauth_state_hash(state, verifier), provider, time.time())).fetchone()
    if row is None:
        raise HTTPException(400, "登录请求已失效，请重新发起登录")
    if not code or len(code) > 1024:
        raise HTTPException(400, "未完成账号授权")
    try:
        redirect = callback_url(provider)
        identity = (await adapter.authenticate(code, redirect, verifier) if verifier
                    else await adapter.authenticate(code, redirect))
    except CredentialsRejected:
        raise HTTPException(401, "账号授权失败") from None
    except ProviderUnavailable:
        raise HTTPException(503, "身份服务暂不可用") from None
    response = RedirectResponse("/#device" if row["device"] else "/", status_code=303)
    response.headers["Referrer-Policy"] = "no-referrer"
    response.delete_cookie("agpm_oauth_state", path="/api/auth/", secure=True, httponly=True, samesite="lax")
    if verifier:
        response.delete_cookie("agpm_github_verifier", path="/api/auth/github/", secure=True, httponly=True,
                               samesite="lax")
    web_session(identity, response)
    return response


@app.post("/api/logout")
def logout(request: Request, response: Response):
    auth = request.headers.get("authorization", "")
    token = auth[7:] if auth.startswith("Bearer ") else request.cookies.get("agpm_session", "")
    with database(write=True) as db:
        db.execute("DELETE FROM sessions WHERE hash=?", (token_hash(token),))
        db.execute("DELETE FROM share_resumes WHERE resume_hash=? OR expires_at<=?",
                   (token_hash(request.cookies.get("share_resume","")),time.time()))
    response.delete_cookie("agpm_session")
    response.delete_cookie("share_resume")
    response.delete_cookie("share_pending")
    return {"ok": True}


@app.get("/api/sessions")
def sessions(request: Request):
    with database() as db:
        user = actor(db, request, web=True)
        return [dict(row) for row in db.execute(
            """SELECT substr(hash, instr(hash, ':') + 1) AS id,label,expires,kind,can_delete FROM sessions
               WHERE user=? AND kind!='web' AND expires>? AND substr(hash, 1, instr(hash, ':'))=?""",
            (user, time.time(), AUTH_PREFIX))]


@app.delete("/api/sessions/{session_id}")
def revoke_session(request: Request, session_id: str):
    with database(write=True) as db:
        user = actor(db, request, web=True)
        if not re.fullmatch(r"[a-f0-9]{64}", session_id) or not db.execute(
                "DELETE FROM sessions WHERE user=? AND kind!='web' AND hash=?",
                (user, AUTH_PREFIX + session_id)).rowcount:
            raise HTTPException(404)
    return {"ok": True}


@app.get("/api/me")
def me(request: Request):
    with database() as db:
        user = actor(db, request)
        tenants = db.execute("SELECT t.*,m.role FROM members m JOIN tenants t ON t.id=m.tenant WHERE m.user=? ORDER BY t.id", (user,))
        return {"username": user, "superAdmin": user in ADMINS, "tenants": [dict(row) for row in tenants]}


@app.get("/api/health")
def health():
    with database() as db:
        db.execute("SELECT 1 FROM tenants LIMIT 1").fetchone()
    strict = updates.directory() is not None or os.getenv("AGPM_REQUIRE_NATIVE_CLIENTS") == "1"
    return {"version": __version__, "commit": os.getenv("AGPM_RUNNING_COMMIT"),
            "ready": bool(client_package()) and (not strict or len(native_clients) == len(TARGETS))}


@app.get("/api/admin/updates")
def update_status(request: Request):
    with database() as db:
        if actor(db, request, web=True) not in ADMINS:
            raise HTTPException(403)
        return updates.status(__version__)


@app.post("/api/admin/updates")
def update_request(request: Request, body: dict):
    with database(write=True) as db:
        user = actor(db, request, web=True)
        if user not in ADMINS:
            raise HTTPException(403)
        action = field(body, "action")
        target = field(body, "target", 150) if action != "check" else ""
        if not updates.enqueue(updates.status(__version__), action, target, user):
            raise HTTPException(409, "升级器未启用、正在工作或目标已变化，请刷新")
        log(db, None, user, "update:" + action, target)
    return {"queued": True}


@app.get("/api/admin/tenants")
def all_tenants(request: Request):
    with database() as db:
        if actor(db, request, web=True) not in ADMINS:
            raise HTTPException(403)
        return [dict(row) for row in db.execute("SELECT t.*, NOT EXISTS(SELECT 1 FROM members WHERE tenant=t.id AND role='admin' AND user NOT IN (SELECT user FROM disabled_users)) AS needs_admin FROM tenants t ORDER BY id")]


@app.post("/api/admin/tenants")
def create_tenant(request: Request, body: dict):
    tenant, label = teams.team_slug(body, "id"), field(body, "label")
    admin = body.get("admin")
    admin_hint = "请填写首位管理员用户名，须为已登录过市场且未停用的账号，最多 100 个字符。"
    if not isinstance(admin, str) or not admin.strip() or len(admin) > 100:
        raise HTTPException(422, admin_hint)
    admin = admin.strip()
    with database(write=True) as db:
        user = actor(db, request, web=True)
        if user not in ADMINS:
            raise HTTPException(403)
        if not access.enabled(db,admin) or not db.execute("SELECT 1 FROM users WHERE name=?", (admin,)).fetchone():
            raise HTTPException(422, admin_hint)
        try:
            db.execute("INSERT INTO tenants VALUES (?,?)", (tenant, label))
            db.execute("INSERT INTO members VALUES (?,?,?)", (tenant, admin, "admin"))
            log(db, tenant, user, "create_tenant", admin)
        except sqlite3.IntegrityError:
            raise HTTPException(409, "团队标识已存在") from None
    return {"id": tenant}


@app.get("/api/t/{tenant}/members")
def members(tenant: str, request: Request):
    with database() as db:
        role(db, tenant, actor(db, request, web=True), ("admin",))
        return [dict(row) for row in db.execute("SELECT user,role,user IN (SELECT user FROM disabled_users) AS disabled FROM members WHERE tenant=? ORDER BY user", (tenant,))]


@app.put("/api/t/{tenant}/members")
def change_member(tenant: str, request: Request, body: dict):
    name, new_role = field(body, "username", 100), field(body, "role")
    if new_role not in ("admin", "reviewer", "publisher", "member", "remove"):
        raise HTTPException(422, "角色无效")
    with database(write=True) as db:
        user = actor(db, request, web=True)
        role(db, tenant, user, ("admin",))
        if name == user:
            raise HTTPException(409, "不能修改本人的管理员角色")
        if not db.execute("SELECT 1 FROM users WHERE name=?", (name,)).fetchone():
            raise HTTPException(422, "成员需要先登录市场")
        access.check_member(db,tenant,name,new_role)
        if new_role in ("reviewer","remove"):
            access.maintenance_change(db,tenant,name,user)
        if new_role == "reviewer":
            db.execute("DELETE FROM plugin_maintainers WHERE tenant=? AND user=?", (tenant, name))
        if new_role == "remove":
            db.execute("DELETE FROM members WHERE tenant=? AND user=?", (tenant, name))
        else:
            db.execute("INSERT INTO members VALUES (?,?,?) ON CONFLICT(tenant,user) DO UPDATE SET role=excluded.role",
                       (tenant, name, new_role))
        log(db, tenant, user, "member:" + new_role, name)
    return {"ok": True}


@app.put("/api/t/{tenant}/plugins/{name}/owner")
def transfer(tenant: str, name: str, request: Request, body: dict):
    target = field(body, "username", 100)
    with database(write=True) as db:
        user = actor(db, request, web=True)
        scope = owner_role(db, tenant, user)
        role(db, tenant, target, ("publisher", "admin"))
        if not access.enabled(db,target):
            raise HTTPException(409,"账号已停用")
        old = db.execute("SELECT owner FROM plugin_owners WHERE tenant=? AND name=?", (tenant, name)).fetchone()
        if not old or (old["owner"] != user and (scope != "admin" or "note" not in body)):
            raise HTTPException(403, "只有所有者或提供原因的团队管理员可转让资源")
        note = field(body, "note", 500) if old["owner"] != user else ""
        audience = access.policy(db,tenant,name)
        if "revision" in body or audience["scope"] != "team" or any(
                sharing.summary(db,tenant,name).values()):
            access.check_revision(audience,body.get("revision"))
        db.execute("UPDATE plugin_owners SET owner=? WHERE tenant=? AND name=?", (target, tenant, name))
        db.execute("DELETE FROM plugin_maintainers WHERE tenant=? AND name=? AND user=?", (tenant, name, target))
        access.bump(db,tenant,name,user)
        log(db, tenant, user, "transfer_owner", json.dumps([name, old["owner"], target, note]))
    return {"ok": True}


def resource_role(db, tenant, user):
    # A collaborator may work on an individual resource without joining its team.
    member = db.execute("SELECT role FROM members WHERE tenant=? AND user=?", (tenant, user)).fetchone()
    if not member:
        if db.execute("SELECT 1 FROM plugin_maintainers WHERE tenant=? AND user=?", (tenant, user)).fetchone():
            return "external"
        raise HTTPException(404, "找不到资源或没有权限")
    return member["role"]


def publication_role(db, tenant, user):
    membership = resource_role(db, tenant, user)
    if membership == "reviewer":
        raise HTTPException(403, "审阅者仅可查看资源")
    return membership


def owner_role(db, tenant, user):
    membership = role(db, tenant, user)
    if membership not in ("admin", "publisher"):
        raise HTTPException(403, "管理资源需要发布者或管理员权限")
    return membership


def maintainer_list(db, tenant, name, request, change=None):
    user = actor(db, request, web=True)
    owner_role(db, tenant, user)
    if not db.execute("""SELECT 1 FROM plugin_owners WHERE tenant=? AND name=? AND owner=?""",
                      (tenant, name, user)).fetchone():
        raise HTTPException(403, "仅资源所有者可管理协作者")
    if change is not None:
        if "revision" in change:
            access.check_revision(access.policy(db,tenant,name), change["revision"])
        target, action = field(change, "username", 100), field(change, "action")
        if target == user:
            raise HTTPException(422, "所有者无需添加为协作者")
        if action == "add":
            if db.execute("""SELECT 1 FROM releases WHERE tenant=? AND name=?
                             AND status='pending' AND base_version IS NULL""", (tenant, name)).fetchone():
                raise HTTPException(409, "请先处理未记录原版本的待审提交，再添加协作者")
            if not access.enabled(db, target) or not db.execute("SELECT 1 FROM users WHERE name=?", (target,)).fetchone():
                raise HTTPException(422, "请填写已登录过市场且未停用的账号")
            if db.execute("SELECT 1 FROM members WHERE tenant=? AND user=? AND role='reviewer'", (tenant, target)).fetchone():
                raise HTTPException(422, "该账号是本团队的只读审阅者")
            result = db.execute("INSERT OR IGNORE INTO plugin_maintainers VALUES (?,?,?)", (tenant, name, target))
        elif action == "remove":
            result = db.execute("DELETE FROM plugin_maintainers WHERE tenant=? AND name=? AND user=?",
                                (tenant, name, target))
        else:
            raise HTTPException(422, "请选择添加或移除")
        if result.rowcount:
            access.bump(db,tenant,name,user)
            log(db, tenant, user, action + "_maintainer", json.dumps([name, target]))
    rows = db.execute("""SELECT user,user IN (SELECT user FROM disabled_users) AS disabled
                         FROM plugin_maintainers WHERE tenant=? AND name=? ORDER BY user""", (tenant, name)).fetchall()
    names = [row["user"] for row in rows]
    if request.query_params.get("details") == "1" or (change and "revision" in change):
        return dict(names=names, disabled=[row["user"] for row in rows if row["disabled"]],
                    revision=access.policy(db,tenant,name)["revision"])
    return names


@app.get("/api/t/{tenant}/plugins/{name}/maintainers")
def maintainers(tenant: str, name: str, request: Request):
    with database() as db:
        return maintainer_list(db, tenant, name, request)


@app.put("/api/t/{tenant}/plugins/{name}/maintainers")
def change_maintainers(tenant: str, name: str, request: Request, body: dict):
    with database(write=True) as db:
        return maintainer_list(db, tenant, name, request, body)


def maintains(db, tenant, name, user):
    return db.execute("SELECT 1 FROM plugin_maintainers WHERE tenant=? AND name=? AND user=?",
                      (tenant, name, user)).fetchone() is not None


@app.post("/api/admin/tenants/{tenant}/admins")
def grant_admin(tenant: str, request: Request, body: dict):
    target, reason = field(body, "username", 100), field(body, "reason", 500)
    with database(write=True) as db:
        user = actor(db, request, web=True)
        if user not in ADMINS:
            raise HTTPException(403)
        access.check_member(db,tenant,target,"admin")
        try:
            db.execute("INSERT INTO members VALUES (?,?,'admin') ON CONFLICT(tenant,user) DO UPDATE SET role='admin'",
                       (tenant, target))
        except sqlite3.IntegrityError:
            raise HTTPException(422, "请检查团队和已登录的用户标识") from None
        log(db, tenant, user, "grant_admin", json.dumps([target, reason]))
    return {"ok": True}


@app.post("/api/device/start")
def device_start(request: Request, body: dict):
    rate(request, "device", 15)
    manage = body.get("manage_access") is True
    delete = body.get("can_delete") is True
    name, token, code = field(body, "name", 100), secrets.token_urlsafe(32), secrets.token_hex(4).upper()
    with database(write=True) as db:
        db.execute("DELETE FROM devices WHERE expires <= ?", (time.time(),))
        db.execute("INSERT INTO devices(token,code,name,expires,can_push,manage_access,can_delete) VALUES (?,?,?,?,?,?,?)",
                   (token_hash(token), token_hash(code), name, time.time() + 300, body.get("publish") is True, manage, delete))
    return {"device_code": token, "user_code": code, "interval": 3, "verification_uri": ORIGIN + "/#device",
            "loopback": True, "manage_access": manage, "can_delete": delete}


@app.post("/api/device/approve")
def device_approve(request: Request, body: dict):
    rate(request, "approve", 20)
    raw = body.get("code")
    if not isinstance(raw, str) or not re.fullmatch(r"[0-9a-fA-F]{8}", raw):
        raise HTTPException(422, "设备码须为 8 位，只用数字 0-9 和字母 A-F，大小写均可。")
    code = token_hash(raw.upper())
    action = field(body, "action")
    if action not in ("inspect", "approve", "deny"):
        raise HTTPException(422)
    with database(write=True) as db:
        user = actor(db, request, web=True)
        if "account" in body and body["account"] != user:
            raise HTTPException(409, "浏览器登录账号已改变，请刷新后重新授权")
        row = db.execute("""SELECT name,can_push,manage_access,can_delete FROM devices
                            WHERE code=? AND expires>? AND user IS NULL AND denied=0""", (code, time.time())).fetchone()
        if not row:
            raise HTTPException(404, "设备码已失效")
        if action == "deny":
            db.execute("UPDATE devices SET denied=1 WHERE code=?", (code,))
        result = {"name": row["name"], "publish": bool(row["can_push"]), "manage_access": bool(row["manage_access"]),
                  "can_delete": bool(row["can_delete"])}
        if action == "approve":
            # Only an explicit confirmation in the new UI grants direct publication.
            scope = 2 if row["can_push"] and body.get("direct") is True else row["can_push"]
            if row["manage_access"] and (body.get("manage_access") is not True or scope == 1):
                raise HTTPException(409, "请刷新页面并明确确认资源权限管理授权")
            if row["can_delete"] and body.get("can_delete") is not True:
                raise HTTPException(409, "请刷新页面并明确确认永久删除权限")
            proof = None
            if body.get("loopback") is True:
                result["proof"] = secrets.token_urlsafe(32)
                proof = token_hash(result["proof"])
            # A legacy approver can set user without confirming the new permission.
            db.execute("UPDATE devices SET user=?,can_push=?,proof=?,manage_access=?,can_delete=? WHERE code=?",
                       (user, scope, proof, 2 * row["manage_access"], 2 * row["can_delete"], code))
        return result


@app.post("/api/device/token")
def device_token(body: dict):
    token = token_hash(field(body, "device_code"))
    now = time.time()
    with database(write=True) as db:
        row = db.execute("SELECT * FROM devices WHERE token=? AND expires>?", (token, now)).fetchone()
        if not row:
            return {"status": "expired"}
        if row["denied"]:
            return {"status": "denied"}
        if row["proof"] and not body.get("proof"):
            return {"status": "callback_required" if body.get("report_callback") is True else "pending"}
        if row["proof"] and not hmac.compare_digest(row["proof"], token_hash(field(body, "proof"))):
            raise HTTPException(403, "本机授权校验失败")
        if not row["user"]:
            if row["next_poll"] > now:
                return {"status": "slow_down"}
            db.execute("UPDATE devices SET next_poll=? WHERE token=?", (now + 2.8, token))
            return {"status": "pending"}
        db.execute("DELETE FROM devices WHERE token=?", (token,))
        kind = ("cli", "cli-publish", "cli-release")[row["can_push"]]
        if row["manage_access"] not in (0, 2) or row["can_delete"] not in (0, 2):
            return {"status": "denied"}
        if row["manage_access"] == 2:
            kind = "cli-release-access" if row["can_push"] == 2 else "cli-access"
        delete = row["can_delete"] == 2
        return {"status": "approved", "token": issue(db, row["user"], kind, row["name"], can_delete=delete),
                "manage_access": row["manage_access"] == 2, "can_delete": delete}


@app.get("/api/examples/issue-summary.zip")
def sample_skill():
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as bundle:
        bundle.writestr("SKILL.md", """---
name: issue-summary
description: 将工单记录整理为便于跟进的问题摘要。
---

按现象、影响、下一步三个小标题整理用户给出的工单。
缺失的信息请标注“待确认”，保留原文中的时间与编号。
""")
    return Response(data.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": "attachment; filename=issue-summary.zip"})


@app.get("/api/signing-key")
def public_key():
    return {"ed25519": signing_key.public_key().public_bytes_raw().hex()}


@app.get("/api/t/{tenant}/sources")
def sources(tenant: str, request: Request):
    with database() as db:
        role(db, tenant, actor(db, request, web=True), ("admin", "publisher"))
        return [key for key, source in SOURCES.items() if source["tenant"] == tenant]


def source_archive(tenant, source):
    spec = SOURCES.get(source)
    if not spec or spec["tenant"] != tenant:
        raise HTTPException(404, "来源未登记")
    # Operators mirror approved Git branches into a local repository.
    repo = Path(spec["repo"]).resolve(strict=True)
    ref = spec.get("ref", "HEAD")
    args = ["git", "-C", str(repo)]
    revision = subprocess.check_output(args + ["rev-parse", "--verify", "--end-of-options", ref + "^{commit}"], timeout=10).decode().strip()
    tree = revision + ":" + spec["path"] if spec.get("path") else revision
    import tempfile
    with tempfile.TemporaryFile() as output:
        subprocess.run(
            ["/bin/sh", "-c", 'ulimit -f 65536; exec "$@"', "git-archive", *args, "archive", "--format=zip", tree],
            stdout=output, stderr=subprocess.DEVNULL, check=True, timeout=20,
        )
        output.seek(0)
        return output.read(MAX_ARCHIVE + 1), {"kind": "git", "name": source, "commit": revision}


def version_key(value):
    return tuple(map(int, value.split(".")))


def check_new_version(version, existing, deleted):
    highest = max((row["version"] for row in (*existing, *deleted) if row["signed"]), key=version_key, default=None)
    if highest and version_key(highest) >= version_key(version):
        raise HTTPException(409, f"新版本必须高于已发布的历史版本 {highest}")


def suggest_version(rows, deleted):
    reserved = {row["version"] for row in (*rows, *deleted)}
    candidates = [row["version"] for row in rows if row["status"] != "rejected"]
    candidates.extend(row["version"] for row in deleted if row["signed"])
    major, minor, patch = max(map(version_key, candidates), default=(1, 0, -1))
    patch += 1
    while f"{major}.{minor}.{patch}" in reserved:
        patch += 1
    return f"{major}.{minor}.{patch}"


def authorize_submission(db, request, tenant, name, device):
    user = actor(db, request, web=not device, push=device)
    membership = publication_role(db, tenant, user)
    owner = db.execute("SELECT owner FROM plugin_owners WHERE tenant=? AND name=?", (tenant, name)).fetchone()
    if owner is None:
        if device and request.state.session_kind not in DIRECT_PUBLISH:
            raise HTTPException(403, "创建资源请重新运行 agpm login --publish 确认发布权限")
        if membership not in ("admin", "publisher"):
            raise HTTPException(403, "只有发布者或团队管理员可以创建插件")
        reserved = db.execute("""SELECT owner FROM deleted_releases WHERE tenant=? AND name=?
                                 ORDER BY revision DESC LIMIT 1""", (tenant, name)).fetchone()
        if reserved and reserved["owner"] != user:
            raise HTTPException(409, "该标识已由原所有者保留，请更换资源标识")
    elif owner["owner"] == user:
        owner_role(db, tenant, user)
    elif not maintains(db, tenant, name, user):
        raise HTTPException(403, "只有所有者或协作者可以提交新版本")
    if hidden(db, tenant, name):
        raise HTTPException(409, "资源已被管理员隐藏，恢复后才能发布")
    direct = (owner is None or owner["owner"] == user) and (not device or request.state.session_kind in DIRECT_PUBLISH)
    return user, direct


def hidden(db, tenant, name):
    return db.execute("SELECT 1 FROM plugin_hides WHERE tenant=? AND name=?", (tenant, name)).fetchone() is not None


@app.post("/api/t/{tenant}/preview")
def preview(tenant: str, request: Request, repository: str = Form(""), ref: str = Form(""),
            source: str = Form(""), bundle: UploadFile | None = File(None)):
    with database() as db:
        user = actor(db, request, web=True)
        membership = publication_role(db, tenant, user)
        if membership not in ("admin", "publisher"):
            if source or not db.execute("""SELECT 1 FROM plugin_maintainers WHERE tenant=? AND user=?""",
                                        (tenant, user)).fetchone():
                raise HTTPException(403, "需要发布权限")
    rate(request, ("preview", user), 12)
    if sum(map(bool, (repository, source, bundle))) != 1:
        raise HTTPException(422, "请选择一种插件来源")
    try:
        if repository:
            data, origin = remote_snapshot(repository, ref)
        elif source:
            data, origin = source_archive(tenant, source)
        else:
            data, origin = bundle.file.read(MAX_ARCHIVE + 1), {"kind": "zip"}
        choices = candidates(archive(data))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    except (zipfile.BadZipFile, RuntimeError, OSError, subprocess.SubprocessError):
        raise HTTPException(422, "读取失败。检查 ZIP 或仓库地址、分支、网络和访问权限。私有仓库可使用登记源。") from None
    token = secrets.token_urlsafe(24)
    with database(write=True) as db:
        if actor(db,request,web=True) != user:
            raise HTTPException(403)
        publication_role(db, tenant, user)
        db.execute("DELETE FROM previews WHERE expires<=?", (time.time(),))
        db.execute("INSERT OR REPLACE INTO previews VALUES (?,?,?,?,?,?)",
                   (tenant, user, token, json.dumps(origin), data, time.time() + 900))
        versions = defaultdict(list)
        for row in db.execute("""SELECT r.name,r.version,r.status,o.owner FROM releases r JOIN plugin_owners o
                               USING(tenant,name) LEFT JOIN plugin_maintainers m
                               ON m.tenant=r.tenant AND m.name=r.name AND m.user=?
                               WHERE r.tenant=? AND ((o.owner=? AND ? IN ('admin','publisher')) OR m.user IS NOT NULL)""",
                               (user, tenant, user, publication_role(db,tenant,user))):
            versions[row["name"]].append(row)
        for choice in choices:
            name = choice["manifest"]["name"]
            if versions[name]:
                audience = access.policy(db,tenant,name)
                choice.update(scope=audience["scope"],revision=audience["revision"])
                choice["suggestion"] = suggest_version(versions[name], deletion.history(db, tenant, name))
                choice["current_version"] = published_version(versions[name])
                choice["pending_version"] = pending_version(versions[name])
                choice["owned"] = versions[name][0]["owner"] == user
                if choice["owned"]:
                    choice["tags"] = sharing.resource_tags(db, tenant, name)
    return {"token": token, "origin": origin, "choices": choices}


def reference_states(db, tenant, metadata, user):
    if metadata["type"] not in COMPOSITES:
        return []
    result = []
    for ref in metadata.get("references", []):
        row = db.execute("""SELECT status,json_extract(manifest,'$.type') AS kind FROM releases
                          WHERE tenant=? AND name=? AND version=? AND status IN ('published','withdrawn','revoked')""",
                         (tenant, *ref.split("@"))).fetchone()
        if not access.paths(db,tenant,*ref.split("@"),user,reference=True):
            row = None
        result.append({"ref": ref, "status": row["status"] if row else "unavailable",
                       "type": row["kind"] if row else None})
    return result


def check_references(db, tenant, metadata, user):
    for item in reference_states(db, tenant, metadata, user):
        if item["status"] != "published":
            raise HTTPException(409, f"本团队没有可用的 {item['ref']}，请重新选择引用版本")


def published_version(rows):
    return max((row["version"] for row in rows if row["status"] == "published"), key=version_key, default="none")


def pending_version(rows):
    # Legacy resources can have multiple proposals. The review list still shows all of them.
    return max((row["version"] for row in rows if row["status"] == "pending"), key=version_key, default=None)


def check_base(rows, base):
    current = published_version(rows)
    if not base:
        raise HTTPException(409, f"共同维护需要原版本。请从版本管理更新，或用 agpm 0.2.7+ 指定 --base-version（当前 {current}）")
    if current != base:
        raise HTTPException(409, f"原版本已变化（当前 {current}），请合并最新改动后重新提交")


def submit(tenant, request, manifest, bundle, source, device, preview_token="", folder="", publish_now=False,
           document=None, base_version=None, publication=None, release_notes="", tags=None, target_ids=None, user_ids=None):
    release_notes = release_notes.strip()
    if len(release_notes) > 2000:
        raise HTTPException(422, "更新说明最多 2000 字")
    if len(manifest) > 65536:
        raise HTTPException(422, "清单过大")
    try:
        metadata = json.loads(manifest)
        name = metadata.get("name") if isinstance(metadata, dict) else None
    except (ValueError, TypeError, RecursionError):
        raise HTTPException(422, "请检查清单的 JSON 格式") from None
    try:
        validate_name(name)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    with database() as db:
        author, _ = authorize_submission(db, request, tenant, name, device)
        if source:
            role(db, tenant, author, ("admin", "publisher"))
    rate(request, ("submit", author), 30)
    try:
        if document is not None:
            if bundle or source or preview_token or metadata["type"] not in DOCUMENTS:
                raise ValueError("在线编辑仅适用于文档资源，不能同时指定其他来源")
            content, origin = document_bundle(metadata, document), {"kind": "editor"}
        elif preview_token:
            with database() as db:
                user = actor(db, request, web=True)
                pending = db.execute("SELECT * FROM previews WHERE tenant=? AND user=? AND token=? AND expires>?",
                                     (tenant, user, preview_token, time.time())).fetchone()
            if not pending:
                raise HTTPException(409, "预览已过期或被另一次导入替换，请重新读取")
            content = select_folder(pending["content"], folder)
            origin = dict(json.loads(pending["origin"]), folder=folder)
        elif source:
            content, origin = source_archive(tenant, source)
        elif bundle:
            content, origin = bundle.file.read(MAX_ARCHIVE + 1), {"kind": "zip"}
        else:
            raise ValueError("请选择归档或已登记来源")
        files = inspect_bundle(content, metadata)
        if metadata["type"] in DOCUMENTS and document is None:
            content = document_bundle(metadata, document_text(files, metadata["type"]))
            files = archive(content)
        elif metadata["type"] == "dsh":
            content, files = sync_dsh_manifest(content, metadata, files)
        descriptor = {"manifest": metadata, "tenant": tenant, "sha256": digest(content), "source": origin,
                      "files": sorted(files)}
        if release_notes:
            descriptor["releaseNotes"] = release_notes
        payload = canonical(descriptor)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    except (KeyError, TypeError, AttributeError, OSError, subprocess.SubprocessError,
            zipfile.BadZipFile, NotImplementedError, RuntimeError):
        raise HTTPException(422, "导入失败。请检查来源、归档结构和插件清单") from None
    version = metadata["version"]
    with database(write=True) as db:
        user, direct = authorize_submission(db, request, tenant, name, device)
        if origin["kind"] == "git":
            role(db, tenant, user, ("admin", "publisher"))
        exists = db.execute("SELECT 1 FROM plugin_owners WHERE tenant=? AND name=?",(tenant,name)).fetchone()
        audience = access.policy(db,tenant,name) if exists else None
        scope = audience["scope"] if audience else "team"
        if publication:
            intent, choice, revision, confirmed_scope = publication
            if intent != ("update" if exists else "create"):
                raise HTTPException(409,"资源已变化，请重新确认创建或更新")
            if exists:
                access.check_revision(audience,revision)
                if choice:
                    raise HTTPException(422,"新版继承原范围")
                if device and direct and confirmed_scope != scope and any(sharing.summary(db,tenant,name).values()):
                    raise HTTPException(409,"请升级客户端后确认现有分享范围")
            elif choice not in ("platform","team","restricted"):
                raise HTTPException(422,"请选择使用范围")
            else:
                scope = choice
        elif scope == "platform" or (exists and any(sharing.summary(db,tenant,name).values())):
            raise HTTPException(409,"请升级客户端后确认使用范围和现有分享")
        check_references(db, tenant, metadata, user)
        if direct and not device and not publish_now:
            raise HTTPException(409, "发布方式已变化，请刷新页面，确认直接发布后重试")
        if publish_now and not direct:
            raise HTTPException(403, "只有资源所有者可以直接发布。协作者请从资源详情的「从此版本更新」提交")
        if tags is not None and not direct:
            raise HTTPException(403, "只有所有者直接发布时可以设置资源标签")
        if target_ids or user_ids:
            if device or exists or not direct or not publication:
                raise HTTPException(422, "仅网页首次发布时可以指定分享对象")
            rate(request, ("batch", user), 30)
        if not direct and db.execute(
                "SELECT count(*) FROM releases WHERE tenant=? AND submitter=? AND status='pending'", (tenant, user)
        ).fetchone()[0] >= 50:
            raise HTTPException(429, "你的待确认版本已达 50 个，请联系资源所有者处理")
        status = "published" if direct else "pending"
        # Use the canonical descriptor. Legacy raw manifests may repeat a JSON key.
        existing = db.execute(
            """SELECT json_extract(descriptor,'$.manifest.type') AS kind,version,signature<>'' AS signed,status
               FROM releases WHERE tenant=? AND name=?""", (tenant, name)
        ).fetchall()
        past = deletion.history(db, tenant, name)
        history = existing or past
        if history and history[0]["kind"] != metadata["type"]:
            raise HTTPException(409, "同一插件的类型不能改变")
        shared = db.execute("SELECT 1 FROM plugin_maintainers WHERE tenant=? AND name=?", (tenant, name)).fetchone()
        if shared or base_version:
            check_base(existing, base_version)
        pending = pending_version(existing)
        if pending:
            raise HTTPException(409, f"已有升级待确认（v{pending}），请在版本管理查看，处理后再提交")
        if past and not exists and not publication:
            raise HTTPException(409, "资源已删除，请刷新或升级客户端后重新创建")
        check_new_version(version, existing, past)
        if existing and not release_notes:
            raise HTTPException(422, "请填写本次更新说明。命令行请升级 agpm 并使用 --release-notes")
        signature = base64.b64encode(signing_key.sign(payload)).decode() if direct else ""
        try:
            db.execute("INSERT OR IGNORE INTO plugin_owners VALUES (?,?,?)", (tenant, name, user))
            if exists:
                access.bump(db,tenant,name,user)
            else:
                initial = past[0]["revision"] + 1 if past else 1
                db.execute("INSERT INTO plugin_access VALUES(?,?,?,?,?,?)",(tenant,name,scope,initial,user,time.time()))
            db.execute("INSERT INTO releases VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                       (tenant, name, version, manifest, payload.decode(), signature, content, user, status,
                        "所有者发布" if direct else "", time.time(), base_version))
        except sqlite3.IntegrityError:
            raise HTTPException(409, "版本已存在，请使用新的版本号") from None
        if tags is not None:
            sharing.save_tags(db, tenant, name, tags)
        if target_ids or user_ids:
            sharing.add_shares(db, tenant, name, version, user, scope, target_ids or [], user_ids or [])
        if preview_token:
            db.execute("DELETE FROM previews WHERE tenant=? AND user=? AND token=?", (tenant, user, preview_token))
        log(db, tenant, user, "push" if device else "submit", name + "@" + version)
        if direct:
            log(db, tenant, user, "publish", name + "@" + version)
        if not exists:
            log(db, tenant, user, "access", json.dumps([name,scope]))
    return {"name": name, "version": version, "status": status, "scope":scope,"tenant":tenant}


@app.get("/api/t/{tenant}/plugins/{name}/publication-context")
def publication_context(tenant: str,name: str,request: Request):
    with database(write=True) as db:
        _, direct = authorize_submission(db, request, tenant, name, request.headers.get("authorization","").startswith("Bearer "))
        if not db.execute("SELECT 1 FROM plugin_owners WHERE tenant=? AND name=?",(tenant,name)).fetchone():
            return {"intent":"create","tags":[]}
        row = access.policy(db,tenant,name)
        versions = db.execute("SELECT version,status FROM releases WHERE tenant=? AND name=?", (tenant,name)).fetchall()
        return {"intent":"update","scope":row["scope"],"revision":row["revision"],
                "tags":sharing.resource_tags(db,tenant,name), "direct":direct,
                "has_shares":any(sharing.summary(db,tenant,name).values()),
                "base_version":published_version(versions), "pending_version":pending_version(versions)}


@app.post("/api/t/{tenant}/v2/releases")
@app.post("/api/t/{tenant}/v2/push")
def upload_v2(tenant: str, request: Request, manifest: str = Form(...), bundle: UploadFile | None = File(None),
              source: str = Form(""), preview_token: str = Form(""), folder: str = Form(""), publish_now: bool = Form(False),
              document: str | None = Form(None), base_version: str | None = Form(None), intent: str = Form(...),
              scope: str = Form(""), revision: int | None = Form(None), confirmed_scope: str = Form(""),
              release_notes: str = Form(""), tags: list[str] | None = Form(None), clear_tags: bool = Form(False),
              target_ids: list[str] | None = Form(None), user_ids: list[str] | None = Form(None)):
    device = request.url.path.endswith("/push")
    if device and (not bundle or source or preview_token or document is not None):
        raise HTTPException(422)
    if clear_tags:
        if device or intent != "update" or tags is not None:
            raise HTTPException(422, "仅网页更新资源时可清空标签，不能同时填写标签")
        # Omission keeps the old set. An explicit empty list uses the same owner,
        # revision and transaction checks as replacing the tags.
        tags = []
    return submit(tenant,request,manifest,bundle,source,device,preview_token,folder,publish_now,document,base_version,
                  (intent,scope,revision,confirmed_scope), release_notes, tags, target_ids, user_ids)


@app.post("/api/t/{tenant}/releases")
def upload(tenant: str, request: Request, manifest: str = Form(...), bundle: UploadFile | None = File(None),
           source: str = Form(""), preview_token: str = Form(""), folder: str = Form(""), publish_now: bool = Form(False),
           document: str | None = Form(None), base_version: str | None = Form(None), release_notes: str = Form("")):
    return submit(tenant, request, manifest, bundle, source, False, preview_token, folder, publish_now, document, base_version, release_notes=release_notes)


@app.post("/api/t/{tenant}/push")
def push_release(tenant: str, request: Request, manifest: str = Form(...), bundle: UploadFile = File(...),
                 base_version: str | None = Form(None), release_notes: str = Form("")):
    return submit(tenant, request, manifest, bundle, "", device=True, base_version=base_version, release_notes=release_notes)


def release(db, tenant, name, version, public=False, with_artifact=False):
    columns = "tenant,name,version,manifest,descriptor,signature,submitter,status,review_note,created,base_version"
    if with_artifact:
        columns += ",artifact"
    row = db.execute(f"SELECT {columns} FROM releases WHERE tenant=? AND name=? AND version=?", (tenant, name, version)).fetchone()
    if not row or (public and row["status"] != "published"):
        raise HTTPException(404, "版本不存在或不可用")
    return row


@app.get("/api/t/{tenant}/reviews")
def reviews(tenant: str, request: Request):
    with database(write=True) as db:
        user = actor(db, request, web=True)
        scope = resource_role(db, tenant, user)
        query = """SELECT a.scope,a.revision,r.name,version,descriptor,status,submitter,review_note,owner,base_version,
                          m.user IS NOT NULL AS maintainer, h.reason AS hidden_reason
                   FROM releases r JOIN plugin_owners USING(tenant,name) JOIN plugin_access a USING(tenant,name)
                   LEFT JOIN plugin_hides h USING(tenant,name)
                   LEFT JOIN plugin_maintainers m ON m.tenant=r.tenant AND m.name=r.name AND m.user=?
                   WHERE r.tenant=?"""
        args = (user, tenant)
        if scope not in ("admin", "reviewer"):
            query += " AND ((owner=? AND ?='publisher') OR m.user IS NOT NULL)"
            args += (user,scope)
        rows = db.execute(query + " ORDER BY created DESC", args).fetchall()
        groups = defaultdict(list)
        for row in db.execute("SELECT name,version,status FROM releases WHERE tenant=? AND status='published'", (tenant,)):
            groups[row["name"]].append(row)
        current = {name: published_version(group) for name, group in groups.items()}
        managed = {r["name"] for r in rows if scope=="admin" or (scope=="publisher" and r["owner"]==user)}
        summaries = {name:sharing.summary(db,tenant,name) for name in managed}
        legacy = {}
        if request.headers.get("X-AGPM-Sharing") != "resource":
            legacy = {name:sharing.legacy_versions(db,tenant,name,state) for name,state in summaries.items()}
        return [{**dict(row), "shares":legacy.get(row["name"]), "sharingState": summaries.get(row["name"]), "descriptor": json.loads(row["descriptor"]), "maintainer": bool(row["maintainer"]),
                 "current_version": current.get(row["name"], "none")} for row in rows]


@app.put("/api/t/{tenant}/plugins/{name}/visibility")
def visibility(tenant: str, name: str, request: Request, body: dict):
    hide, note = body.get("hidden"), field(body, "note", 500)
    if not isinstance(hide, bool):
        raise HTTPException(422, "请选择隐藏或恢复")
    with database(write=True) as db:
        user = actor(db, request, web=True)
        role(db, tenant, user, ("admin",))
        if not db.execute("SELECT 1 FROM plugin_owners WHERE tenant=? AND name=?", (tenant, name)).fetchone():
            raise HTTPException(404)
        if hidden(db, tenant, name) == hide:
            raise HTTPException(409, "可见性已改变，请刷新列表")
        # Keep the block even for resources with no published versions. Only restore
        # versions that were distributed when the administrator hid the resource.
        audience = access.policy(db,tenant,name)
        if "revision" in body or not hide:
            access.check_revision(audience,body.get("revision"))
        access.bump(db,tenant,name,user)
        if hide:
            access.terminate(db,tenant,name,user)
            db.execute("INSERT INTO plugin_hides VALUES (?,?,?)", (tenant, name, note))
        else:
            db.execute("DELETE FROM plugin_hides WHERE tenant=? AND name=?", (tenant, name))
        before, after = ("published", "hidden") if hide else ("hidden", "published")
        db.execute("UPDATE releases SET status=? WHERE tenant=? AND name=? AND status=?",
                   (after, tenant, name, before))
        log(db, tenant, user, "hide" if hide else "restore", json.dumps([name, note]))
    return {"hidden": hide}


@app.post("/api/t/{tenant}/releases/{name}/{version}/review")
def review(tenant: str, name: str, version: str, request: Request, body: dict):
    decision = field(body, "decision")
    note = field(body, "note", 500)
    transitions = {"publish": ("pending", "published"), "reject": ("pending", "rejected"),
                   "withdraw": ("published", "withdrawn"), "revoke": ("published", "revoked")}
    if decision not in transitions:
        raise HTTPException(422)
    expected, status = transitions[decision]
    with database(write=True) as db:
        user = actor(db, request, web=True)
        scope = owner_role(db, tenant, user)
        owner = db.execute("SELECT owner FROM plugin_owners WHERE tenant=? AND name=?", (tenant, name)).fetchone()
        if not owner or (owner["owner"] != user and (decision == "publish" or scope != "admin")):
            raise HTTPException(403, "只有所有者可以管理发布，管理员可驳回、下架或撤销")
        if decision == "publish" and hidden(db, tenant, name):
            raise HTTPException(409, "资源已被管理员隐藏")
        item = release(db, tenant, name, version)
        if expected == "published" and item["status"] == "hidden":
            expected = "hidden"
        if item["status"] != expected:
            raise HTTPException(409, "版本状态已改变，请刷新列表")
        if field(body, "sha256") != json.loads(item["descriptor"])["sha256"]:
            raise HTTPException(409, "待审摘要已改变")
        signature = item["signature"]
        # A web confirmation also describes the version that will remain after
        # withdrawal. Reject a stale preview even if the selected archive is unchanged.
        if decision == "publish" or "revision" in body:
            audience = access.policy(db,tenant,name)
            if "revision" in body or audience["scope"]=="platform" or any(sharing.summary(db,tenant,name).values()):
                access.check_revision(audience,body.get("revision"))
        if decision == "publish":
            check_references(db, tenant, json.loads(item["descriptor"])["manifest"],user)
            versions = db.execute("""SELECT version,status,signature<>'' AS signed FROM releases
                                     WHERE tenant=? AND name=?""", (tenant, name)).fetchall()
            if item["base_version"]:
                check_base(versions, item["base_version"])
            check_new_version(version, versions, deletion.history(db, tenant, name))
            signature = base64.b64encode(signing_key.sign(item["descriptor"].encode())).decode()
        db.execute("UPDATE releases SET status=?, signature=?, review_note=? WHERE tenant=? AND name=? AND version=?",
                   (status, signature, note, tenant, name, version))
        access.bump(db,tenant,name,user)
        log(db, tenant, user, decision, name + "@" + version)
    return {"status": status}


@app.get("/api/t/{tenant}/plugins/{name}/latest")
def latest(tenant: str, name: str, request: Request):
    with database(write=True) as db:
        user = actor(db,request)
        rows = db.execute("SELECT version FROM releases WHERE tenant=? AND name=? AND status='published'",
                          (tenant, name))
        version = max((row["version"] for row in rows), default=None, key=version_key)
        if not version or not access.paths(db,tenant,name,version,user):
            raise HTTPException(404, "未找到可安装版本")
        return {"version": version}


@app.get("/api/t/{tenant}/plugins")
def plugins(tenant: str, request: Request, q: str = "", kind: str = "", order: str = "name",
            offset: int = 0, limit: int = 100, brief: bool = False):
    if offset < 0 or not 1 <= limit <= 100:
        raise HTTPException(422)
    if order not in ("name", "popular", "recent"):
        raise HTTPException(422, "排序方式无效")
    with database(write=True) as db:
        user = actor(db, request)
        role(db, tenant, user)
        rows = db.execute("""SELECT r.name,r.version,json_remove(r.descriptor,'$.files') AS descriptor,
                                    json_array_length(r.descriptor,'$.files') AS file_count,r.created,o.owner,
                                    m.user AS maintainer,t.tags
                             FROM releases r JOIN plugin_owners o ON r.tenant=o.tenant AND r.name=o.name
                             LEFT JOIN plugin_tags t ON t.tenant=r.tenant AND t.name=r.name
                             LEFT JOIN plugin_maintainers m ON m.tenant=r.tenant AND m.name=r.name AND m.user=?
                             WHERE r.tenant=? AND r.status='published'""", (user, tenant))
        items = sorted(rows, key=lambda row: version_key(row["version"]), reverse=True)
        installs = dict(db.execute("""SELECT name,count(DISTINCT user) FROM events
            WHERE tenant=? AND stage='installed' AND at>=? GROUP BY name""", (tenant, time.time() - 30 * 86400)))
        comments = dict(db.execute("SELECT name,count(*) FROM comments WHERE tenant=? GROUP BY name", (tenant,)))
        result, seen = [], set()
        for row in items:
            info = json.loads(row["descriptor"])
            meta = info["manifest"]
            routes = access.paths(db,tenant,row["name"],row["version"],user,base=True)
            if row["name"] in seen or not routes:
                continue
            seen.add(row["name"])
            tags = json.loads(row["tags"]) if row["tags"] else []
            if sharing.matches(meta, "", tags, q, kind):
                info["tags"] = tags
                info.update(installs30d=installs.get(row["name"], 0), comments=comments.get(row["name"], 0),
                            owned="owner" in routes, maintainer="maintainer" in routes, submittedAt=row["created"])
                info["scope"] = access.policy(db,tenant,row["name"])["scope"]
                if info["scope"]=="restricted":
                    info["comments"] = 0
                info["fileCount"] = row["file_count"]
                result.append(info)
        sort_key = {
            "name": lambda item: (item["manifest"]["name"],),
            "popular": lambda item: (-item["installs30d"], item["manifest"]["name"]),
            "recent": lambda item: (-item["submittedAt"], item["manifest"]["name"]),
        }[order]
        page = sorted(result, key=sort_key)[offset:offset + limit]
        if brief:
            return [{"manifest": {k: item["manifest"][k] for k in ("name", "version", "title", "type")}}
                    for item in page]
        return page


def visible_plugin(db, tenant, name):
    if access.policy(db,tenant,name)["scope"]=="restricted":
        raise HTTPException(404)
    if not db.execute("SELECT 1 FROM releases WHERE tenant=? AND name=? AND status='published' LIMIT 1",
                      (tenant, name)).fetchone():
        raise HTTPException(404, "插件不存在或不可用")


@app.get("/api/t/{tenant}/plugins/{name}/comments")
def comments(tenant: str, name: str, request: Request, before: int | None = None):
    with database(write=True) as db:
        user = actor(db, request)
        membership = role(db, tenant, user)
        visible_plugin(db, tenant, name)
        rows = db.execute("""SELECT c.id,c.author,c.body,c.created,u.label FROM comments c JOIN users u ON c.author=u.name
            WHERE c.tenant=? AND c.name=? AND (? IS NULL OR c.id<?) ORDER BY c.id DESC LIMIT 31""",
            (tenant, name, before, before)).fetchall()
        return {"items": [
            {"id": row["id"], "label": row["label"], "body": row["body"], "created": row["created"],
             "canDelete": row["author"] == user or membership == "admin"} for row in rows[:30]
        ], "next": rows[29]["id"] if len(rows) > 30 else None}


@app.post("/api/t/{tenant}/plugins/{name}/comments", status_code=201)
def add_comment(tenant: str, name: str, request: Request, body: dict):
    with database(write=True) as db:
        user = actor(db, request, web=True)
        role(db, tenant, user)
        visible_plugin(db, tenant, name)
        rate(request, ("comment", user), 10)
        content = field(body, "body", 2000)
        cursor = db.execute("INSERT INTO comments(tenant,name,author,body,created) VALUES (?,?,?,?,?)",
                            (tenant, name, user, content, time.time()))
        return {"id": cursor.lastrowid}


@app.delete("/api/t/{tenant}/plugins/{name}/comments/{comment_id}")
def delete_comment(tenant: str, name: str, comment_id: int, request: Request):
    with database(write=True) as db:
        user = actor(db, request, web=True)
        membership = role(db, tenant, user)
        visible_plugin(db, tenant, name)
        row = db.execute("SELECT author FROM comments WHERE tenant=? AND name=? AND id=?",
                         (tenant, name, comment_id)).fetchone()
        if not row or (row["author"] != user and membership != "admin"):
            raise HTTPException(404, "评论不存在或没有权限")
        db.execute("DELETE FROM comments WHERE id=?", (comment_id,))
        log(db, tenant, user, "delete_comment", f"{name}/{comment_id}")
    return {"ok": True}


@app.get("/api/t/{tenant}/releases/{name}/{version}")
def resolve(tenant: str, name: str, version: str, request: Request):
    with database(write=True) as db:
        user = actor(db, request)
        item = release(db,tenant,name,version,public=True)
        descriptor,signature,routes = access.distribution(db,item,user,signing_key,"resolve")
        # All published versions share the resource audience checked by distribution.
        # Keep the CLI's bounded resolution response independent of changelog size.
        history = request.headers.get("X-AGPM-Changelog") == "all"
        notes = dict(db.execute(
            """SELECT version, CASE WHEN ? THEN json_extract(descriptor,'$.releaseNotes') END
               FROM releases WHERE tenant=? AND name=? AND status='published'""", (history, tenant, name)))
        versions = sorted(notes, key=version_key, reverse=True)
        audience = access.policy(db,tenant,name)
        review = {}
        if history and ("owner" in routes or "maintainer" in routes):
            review["pending_version"] = pending_version(db.execute(
                "SELECT version,status FROM releases WHERE tenant=? AND name=? AND status='pending'", (tenant, name)))
        return {"descriptor":descriptor,"signature":signature,"owned":"owner" in routes,"paths":routes,
                **review,
                "tags":sharing.resource_tags(db, tenant, name),
                "current_version":versions[0],"versions":versions,**({"versionNotes": notes} if history else {}),
                "maintainer":"maintainer" in routes,"scope":audience["scope"],
                "revision":audience["revision"],"commentsAllowed":"team" in routes,
                "references":reference_states(db,tenant,json.loads(item["manifest"]),user)}


def require_review(db,tenant,name,user):
    if maintains(db, tenant, name, user):
        return
    membership = role(db,tenant,user)
    if membership in ("admin","reviewer"):
        return
    if membership!="publisher" or not db.execute("SELECT 1 FROM plugin_owners WHERE tenant=? AND name=? AND owner=?",
                                                  (tenant,name,user)).fetchone():
        raise HTTPException(404)


@app.get("/api/t/{tenant}/releases/{name}/{version}/compare")
def compare_releases(tenant: str, name: str, version: str, base: str, request: Request, review: bool = False):
    with database(write=True) as db:
        user = actor(db, request, web=True)
        rate(request, ("compare", user), 30)
        if base == version:
            raise HTTPException(422, "请选择两个不同的版本")
        if review:
            require_review(db, tenant, name, user)
        before = release(db, tenant, name, base, public=True)
        after = release(db, tenant, name, version, public=not review)
        if review:
            versions = db.execute("SELECT version,status FROM releases WHERE tenant=? AND name=?", (tenant, name))
            if after["status"] != "pending" or published_version(versions) != base:
                raise HTTPException(409, "在架或待审版本已变化，请刷新列表")
            access.verified_descriptor(before, signing_key)
            log(db, tenant, user, "review_compare", json.dumps([name, base, version]))
        else:
            for row in (before, after):
                access.distribution(db, row, user, signing_key, "compare")
        # Fetch only after authorization, then release the write lock before expanding ZIPs.
        archives = [(row, db.execute("SELECT artifact FROM releases WHERE tenant=? AND name=? AND version=?",
                                     (tenant, name, row["version"])).fetchone()[0]) for row in (before, after)]
    try:
        return compare(*archives)
    except (ValueError, KeyError, TypeError, OSError, RuntimeError, zipfile.BadZipFile):
        raise HTTPException(409, "归档内容与版本不符，无法对比") from None


@app.get("/api/t/{tenant}/releases/{name}/{version}/document")
def read_document(tenant: str, name: str, version: str, request: Request, review: bool = False):
    with database(write=True) as db:
        user = actor(db, request, web=True)
        row = release(db,tenant,name,version,public=not review)
        if review:
            require_review(db,tenant,name,user)
        else:
            access.distribution(db,row,user,signing_key,"document")
        meta = json.loads(row["manifest"])
        kind = meta["type"]
        if kind not in DOCUMENTS:
            raise HTTPException(404, "此资源没有在线正文")
        data = db.execute("SELECT artifact FROM releases WHERE tenant=? AND name=? AND version=?",
                          (tenant, name, version)).fetchone()[0]
        result = {"text": document_text(archive(data), kind)}
        if meta.get("references"):
            result["references"] = reference_states(db, tenant, meta,user)
        if review and (maintains(db, tenant, name, user) or db.execute(
                "SELECT 1 FROM plugin_owners WHERE tenant=? AND name=? AND owner=?", (tenant, name, user)).fetchone()):
            versions = db.execute("SELECT version,status FROM releases WHERE tenant=? AND name=?",
                                  (tenant, name)).fetchall()
            result["suggestion"] = suggest_version(versions, deletion.history(db, tenant, name))
        return result


@app.get("/api/t/{tenant}/releases/{name}/{version}/artifact")
def artifact(tenant: str, name: str, version: str, request: Request):
    with database(write=True) as db:
        user = actor(db,request)
        item = release(db, tenant, name, version, public=True, with_artifact=True)
        access.distribution(db,item,user,signing_key,"artifact")
        return Response(item["artifact"], media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{name}-{version}.zip"'})


@app.get("/api/t/{tenant}/releases/{name}/{version}/review-artifact")
def review_artifact(tenant: str, name: str, version: str, request: Request):
    with database(write=True) as db:
        user = actor(db, request, web=True)
        require_review(db,tenant,name,user)
        item = release(db,tenant,name,version,with_artifact=True)
        return Response(item["artifact"], media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{name}-{version}.zip"'})


@app.post("/api/t/{tenant}/events")
def events(tenant: str, request: Request, body: dict):
    event_id, name, version, agent, stage = (field(body, k, 80) for k in ("id", "name", "version", "agent", "stage"))
    reason = body.get("reason", "")
    if (not re.fullmatch(r"[a-f0-9]{32}", event_id) or not valid_agent(agent)
            or stage not in ("installed", "failed", "verified", "verify_failed", "updated", "rolled_back")
            or reason not in ("", "configuration", "download", "verification", "runtime")):
        raise HTTPException(422)
    with database(write=True) as db:
        user = actor(db, request)
        rate(request, ("events", user), 120)
        item = release(db, tenant, name, version, public=True)
        _,_,routes = access.distribution(db,item,user,signing_key,"event:"+stage)
        if agent != "dsh" and json.loads(item["manifest"])["type"] == "dsh":
            raise HTTPException(422, "DSH 插件只能上报 dsh 安装目标")
        if not access.internal(routes) or not db.execute(
                "SELECT 1 FROM members WHERE tenant=? AND user=?", (tenant, user)).fetchone():
            return {"ok":True}
        if stage in ("verified", "verify_failed"):
            opposite = "verify_failed" if stage == "verified" else "verified"
            db.execute("DELETE FROM events WHERE tenant=? AND user=? AND id=? AND stage=?",
                       (tenant, user, event_id, opposite))
        db.execute("INSERT OR IGNORE INTO events VALUES (?,?,?,?,?,?,?,?,?)",
                   (tenant, user, event_id, name, version, agent, stage, reason, time.time()))
    return {"ok": True}


@app.get("/api/t/{tenant}/metrics")
def metrics(tenant: str, request: Request, days: int = 30):
    if days not in (7, 30):
        raise HTTPException(422)
    with database() as db:
        role(db, tenant, actor(db, request, web=True), ("admin", "reviewer"))
        args = (tenant, time.time() - days * 86400)
        query = " FROM events WHERE tenant=? AND at>=?"
        counts = [dict(row) for row in db.execute("SELECT stage, count(*) AS total" + query + " GROUP BY stage", args)]
        users = db.execute("SELECT count(DISTINCT user)" + query + " AND stage='installed'", args).fetchone()[0]
        agents = [dict(row) for row in db.execute("SELECT agent,count(*) AS total" + query + " AND stage='installed' GROUP BY agent", args)]
        failures = [dict(row) for row in db.execute("SELECT reason,count(*) AS total" + query + " AND stage IN ('failed','verify_failed') GROUP BY reason", args)]
        popular = [dict(row) for row in db.execute("SELECT name,count(DISTINCT user) AS total" + query + " AND stage='installed' GROUP BY name ORDER BY total DESC LIMIT 10", args)]
        trend = [dict(row) for row in db.execute(
            "SELECT date(at,'unixepoch','+8 hours') AS day, count(*) AS total" + query
            + " AND stage='installed' GROUP BY day ORDER BY day", args)]
        return {"counts": counts, "users": users, "agents": agents, "failures": failures,
                "popular": popular, "trend": trend}


CLIENT_NAME = f"agent-plugin-market-{__version__}.tgz"


def load_clients():
    root = Path(__file__).resolve().parent
    default = root.parent / "dist/clients" if (root.parent / "package.json").is_file() else root / "clients"
    directory = Path(os.getenv("AGPM_CLIENT_DIR") or default)
    clients = {}
    for target in TARGETS:
        try:
            data = read_client(directory, __version__, target)
        except FileNotFoundError:
            continue
        except (OSError, ValueError) as exc:
            logging.getLogger(__name__).warning("跳过 %s 客户端 · %s", target, exc)
            continue
        descriptor = {"kind": "agpm-client", "target": target, "version": __version__,
                      "filename": filename(__version__, target), "size": len(data), "sha256": digest(data)}
        signature = base64.b64encode(signing_key.sign(canonical(descriptor))).decode()
        clients[target] = ({"descriptor": descriptor, "signature": signature}, data)
    return clients


# Serve the exact bytes attested at startup, even during a deployment.
native_clients = load_clients()


@lru_cache(maxsize=1)
def source_client(root):
    return build_client(root, __version__)


@lru_cache(maxsize=2)
def packaged_client(path):
    return path.read_bytes()


def client_package() -> bytes | None:
    configured = os.environ.get("AGPM_CLIENT_TARBALL")
    root = Path(__file__).resolve().parent
    if configured:
        path = Path(configured)
        return packaged_client(path) if path.is_file() else None
    for path in (root / CLIENT_NAME, root / "web" / CLIENT_NAME, root.parent / "dist" / CLIENT_NAME):
        if path.is_file():
            return packaged_client(path)
    if (root.parent / "package.json").is_file():
        try:
            return source_client(root.parent)
        except (OSError, ValueError, KeyError, TypeError):
            return None


@app.get("/api/client")
def client_info():
    package = client_package()
    info = {"version": __version__, "available": bool(package),
            "platforms": {target: item[0] for target, item in native_clients.items()}}
    if package:
        data = package
        descriptor = {"kind": "agpm-client", "target": "npm", "version": __version__,
                      "filename": CLIENT_NAME, "size": len(data), "sha256": digest(data)}
        info["npm"] = {"descriptor": descriptor,
                       "signature": base64.b64encode(signing_key.sign(canonical(descriptor))).decode()}
    # Only publish credential-free HTTPS mirror URLs suitable for shell snippets.
    mirror = os.getenv("AGPM_PIP_INDEX_URL", "")
    if re.fullmatch(r"https://[A-Za-z0-9.-]+(:[0-9]+)?(/[A-Za-z0-9._~/-]*)?", mirror):
        info["pipIndex"] = mirror
    return info


@app.get("/api/client/download/{target}")
def native_download(target: str):
    if target not in native_clients:
        raise HTTPException(404)
    meta, data = native_clients[target]
    name = meta["descriptor"]["filename"]
    return Response(data, media_type="application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="{name}"',
                             "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


@app.get("/api/client/download")
def client_download():
    data = client_package()
    if not data:
        raise HTTPException(404)
    return Response(data, media_type="application/gzip",
                    headers={"Content-Disposition": f'attachment; filename="{CLIENT_NAME}"',
                             "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


teams.register(app,database,actor,role,log,rate,field,ADMINS)
activity.register(app,database,actor,ADMINS,version_key)
sharing.register(app,database,actor,role,log,rate,field,token_hash,ORIGIN,version_key)
deletion.register(app, database, actor, owner_role, hidden, log, version_key)
app.mount("/", StaticFiles(directory=Path(__file__).resolve().parent / "web", html=True), name="web")
