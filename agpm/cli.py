"""Install signed marketplace packages into local agents."""
import argparse
import base64
from contextlib import contextmanager
import getpass
from http.server import BaseHTTPRequestHandler, HTTPServer
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
import uuid
import webbrowser
import warnings
import zipfile

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from . import __version__, dsh
from .cli_help import build_parser, show_help
from .network import tailnet_origin
from .package import (DOCUMENTS, MAX_ARCHIVE, SLUG, SLUG_RULE, TEAM_HINT, VERSION_HINT, ManifestFormatError,
                      archive, digest, document_text, executables, inspect_bundle, skill_header, valid_agent,
                      normalize_tags, valid_version, validate_name)

STATE = Path(os.getenv("AGPM_STATE_DIR", Path.home() / ".local/state/agpm")).resolve()
SERVER = os.getenv("AGPM_ORIGIN", "http://127.0.0.1:8000").rstrip("/")
BUILTIN_AGENTS = ("zcode", "codex")
PROFILE = {}


class ClientError(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def use_tailnet():
    return tailnet_origin(SERVER, PROFILE.get("tailnet"))


def secure_origin():
    if use_tailnet():
        return
    url = urlsplit(SERVER)
    try:
        port = url.port
    except ValueError:
        raise ClientError("市场端口无效") from None
    if (url.username is not None or port == 0 or url.netloc.endswith(":")
            or any(c.isspace() for c in SERVER) or any(c in SERVER for c in "?#\\") or url.path
            or not url.hostname
            or (url.scheme != "https" and not (url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1")))):
        raise ClientError("市场地址须使用 HTTPS，本机测试可用 HTTP")


def api(path, body=None, authenticated=True, binary=False, content_type="application/json", method=None):
    secure_origin()
    headers = {}
    if authenticated:
        session = session_for(SERVER)
        if session.get("origin") != SERVER:
            raise ClientError("请先运行 agpm login")
        headers["Authorization"] = "Bearer " + session["token"]
    if body is not None:
        headers["Content-Type"] = content_type
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
    request = Request(SERVER + "/api" + path, body, headers, method=method)
    try:
        if use_tailnet() or urlsplit(SERVER).hostname in ("127.0.0.1", "localhost", "::1"):
            from urllib.request import ProxyHandler
            opener = build_opener(ProxyHandler({}), NoRedirect())
        else:
            opener = build_opener(NoRedirect())
        with opener.open(request, timeout=20) as response:
            data = response.read(MAX_ARCHIVE + 1 if binary else 2 * 1024 * 1024)
            return data if binary else json.loads(data)
    except HTTPError as exc:
        message = ""
        try:
            message = json.loads(exc.read(8192)).get("detail", "")
        except (ValueError, AttributeError):
            pass
        raise ClientError(f"市场请求失败 ({exc.code})" + (f" · {message}" if isinstance(message, str) else "")) from None
    except (URLError, TimeoutError):
        raise ClientError("无法连接市场，请检查网络和 AGPM_ORIGIN") from None


def read_json(path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def atomic_write(path, data, mode=0o600):
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def save_json(path, value):
    atomic_write(path, json.dumps(value, indent=2, ensure_ascii=False).encode())


@contextmanager
def lock(path=None):
    path = path or STATE / ".lock"
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with path.open("a") as handle:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def session_path(origin):
    return STATE / "sessions" / (digest(origin.encode()) + ".json")


def session_for(origin):
    saved = read_json(session_path(origin), None)
    if saved is not None:
        return saved
    old = read_json(STATE / "session.json", {})
    return old if old.get("origin") == origin else {}


def forget_legacy(origin):
    old = STATE / "session.json"
    if read_json(old, {}).get("origin") == origin:
        old.unlink(missing_ok=True)


def registry():
    return read_json(STATE / "markets.json", {"default": None, "markets": {}})


def select_market(name=None):
    global PROFILE, SERVER
    config = registry()
    items = config["markets"]
    selector = name or os.getenv("AGPM_MARKET")
    if selector is None:
        selector = os.getenv("AGPM_ORIGIN") or config["default"]
    PROFILE = {}
    if selector in items:
        PROFILE = items[selector]
    elif selector:
        origin = selector.rstrip("/")
        PROFILE = next((item for item in items.values() if item["origin"] == origin), {})
        if not PROFILE and (not origin or origin != os.getenv("AGPM_ORIGIN", "").rstrip("/")):
            raise ClientError("市场未注册，请先运行 agpm market add")
    SERVER = PROFILE.get("origin") or os.getenv("AGPM_ORIGIN", "http://127.0.0.1:8000").rstrip("/")
    secure_origin()


def check_team_id(value):
    if len(value) > 50 or not SLUG.fullmatch(value):
        raise ClientError(TEAM_HINT)


def market_command(args):
    global SERVER, PROFILE
    with lock():
        config = registry()
        items = config["markets"]
        if args.operation == "list":
            for name, item in items.items():
                active = "*" if config["default"] == name else " "
                state = "有会话" if session_for(item["origin"]) else "未登录"
                print(f"{active} {name}  {item['origin']}  {item.get('tenant') or '-'}  {state}")
            if not items:
                print("尚未注册市场。使用 agpm market add --help 查看用法。")
            return
        name = args.name
        if args.operation == "add":
            SERVER = args.url.rstrip("/")
            if not SLUG.fullmatch(name):
                raise ClientError(f"市场别名{SLUG_RULE}，如 my-market。")
            if args.tenant:
                check_team_id(args.tenant)
            if name in items or any(item["origin"] == SERVER for item in items.values()):
                raise ClientError("别名或地址已注册，请查看 agpm market list")
            PROFILE = {"origin": SERVER, "tenant": args.tenant, "tailnet": args.tailnet}
            secure_origin()
            if args.tailnet and not use_tailnet():
                raise ClientError("--tailnet 仅适用于 Tailscale 内网 HTTP 地址")
            if args.key:
                key = args.key
            else:
                if not sys.stdin.isatty():
                    raise ClientError("非交互注册市场须指定 --key")
                key = api("/signing-key", authenticated=False)["ed25519"]
                print(f"市场 {SERVER} 的签名公钥：{key}")
                if not confirm("请与管理员核对。确认信任该公钥？"):
                    raise ClientError("注册已取消，也可以用 --key 指定可信公钥")
            if len(key) != 64 or len(bytes.fromhex(key)) != 32:
                raise ClientError("请提供 64 位十六进制 Ed25519 公钥")
            PROFILE["key"] = key
            items[name] = PROFILE
            if not config["default"]:
                config["default"] = name
        elif name not in items:
            raise ClientError("找不到该市场")
        elif args.operation == "use":
            config["default"] = name
        elif args.operation == "remove":
            origin = items[name]["origin"]
            if any(item["origin"] == origin for item in read_json(index_file(), {}).values()):
                raise ClientError("仍有本机安装，请先按市场卸载插件")
            session_path(origin).unlink(missing_ok=True)
            forget_legacy(origin)
            del items[name]
            if config["default"] == name:
                config["default"] = next(iter(items), None)
        save_json(STATE / "markets.json", config)
        print("默认市场 · " + (config["default"] or "未设置"))


class LoginCallback(BaseHTTPRequestHandler):
    timeout = 1

    def log_message(self, *args):
        pass  # Callback paths contain a one-time proof.

    def do_GET(self):
        host = f"127.0.0.1:{self.server.server_port}"
        prefix = f"/agpm/{self.server.state}/"
        proof = self.path.removeprefix(prefix)
        if (self.headers.get("Host") != host or not self.path.startswith(prefix)
                or not re.fullmatch(r"[a-zA-Z0-9_-]{43}", proof)):
            self.send_error(404)
            return
        self.server.proof = proof
        self.send_response(200)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write("已收到授权，请返回终端查看登录结果。可以关闭此页。".encode())


@contextmanager
def login_browser(code, enabled, loopback):
    listener = None
    if enabled and loopback:
        try:
            listener = HTTPServer(("127.0.0.1", 0), LoginCallback)
        except OSError:
            pass
    try:
        url = SERVER + "/#device"
        if listener:
            listener.state = secrets.token_hex(16)
            listener.proof = None
            url += f"={code}.{listener.server_port}.{listener.state}"
        opened = False
        if enabled:
            try:
                opened = webbrowser.open(url)
            except (OSError, webbrowser.Error):
                pass
        print(f"设备码 {code}（5 分钟有效）。请核对账号、设备码和权限。", flush=True)
        print(f"若未打开浏览器，请访问 {SERVER}/#device，输入设备码", flush=True)
        yield listener if opened else None
    finally:
        if listener:
            listener.server_close()


def login(publish=False, no_browser=False, manage_access=False, can_delete=False):
    data = {"name": socket.gethostname()[:100], "publish": publish, "manage_access": manage_access,
            "can_delete": can_delete}
    info = api("/device/start", data, authenticated=False)
    if can_delete and info.get("can_delete") is not True:
        raise ClientError("市场不支持删除授权，请升级服务端")
    if manage_access and info.get("manage_access") is not True:
        raise ClientError("市场不支持资源权限管理授权，请升级服务端")
    interval = info["interval"]
    deadline = time.monotonic() + 300
    auto = not no_browser and sys.stdin.isatty() and not os.getenv("SSH_CONNECTION")
    if sys.platform.startswith("linux") and (not (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY"))
                                             or os.getenv("REMOTE_CONTAINERS") or os.getenv("CODESPACES")):
        auto = False
    with login_browser(info["user_code"], auto, info.get("loopback")) as listener:
        while time.monotonic() < deadline:
            if listener:
                poll = min(deadline, time.monotonic() + interval)
                while not listener.proof and time.monotonic() < poll:
                    listener.timeout = max(0, poll - time.monotonic())
                    listener.handle_request()
            else:
                time.sleep(interval)
            data = {"device_code": info["device_code"]}
            if listener:
                data["report_callback"] = True
                if listener.proof:
                    data["proof"], listener.proof = listener.proof, None
            reply = api("/device/token", data, authenticated=False)
            if reply["status"] == "callback_required" and listener:
                # Allow a late redirect, but never exchange without its proof.
                listener.timeout = 5
                listener.handle_request()
                if listener.proof:
                    continue
                print("未收到本机回调，改用新的手动设备码。")
                return login(publish, no_browser=True, manage_access=manage_access, can_delete=can_delete)
            if reply["status"] == "approved":
                if can_delete and reply.get("can_delete") is not True:
                    raise ClientError("市场未授予删除权限，已保留原登录。请确认服务端版本后重试")
                if manage_access and reply.get("manage_access") is not True:
                    raise ClientError("市场未授予资源管理权限，已保留原登录。请确认服务端版本后重试")
                with lock():
                    save_json(session_path(SERVER), {"origin": SERVER, "token": reply["token"]})
                    forget_legacy(SERVER)
                print("已登录市场")
                return
            if "proof" in data and reply["status"] in ("pending", "slow_down"):
                # A premature callback must not bypass the server's polling interval.
                time.sleep(interval)
            if reply["status"] == "slow_down":
                interval += 5
            if reply["status"] == "denied":
                raise ClientError("设备授权已被拒绝")
            if reply["status"] == "expired":
                break
    raise ClientError("设备码已过期")


def detect(agent):
    try:
        home = Path.home()
        return bool(shutil.which(agent) or (home / f".{agent}").exists()
                    or agent == "zcode" and Path("/Applications/ZCode.app").exists())
    except OSError:
        return False


def confirm(prompt):
    if not sys.stdin.isatty():
        raise ClientError("非交互模式请显式指定 --yes 确认操作")
    return input(prompt + " [y/N] ").strip().lower() == "y"


def select_targets(args):
    choice = args.agent
    if choice is None:
        if not sys.stdin.isatty():
            raise ClientError("非交互模式须明确指定 --agent")
        available = [agent for agent in BUILTIN_AGENTS if detect(agent)]
        if available:
            print("检测到内置适配 · " + ", ".join(available))
        default = available[0] if available else ""
        hint = f" [{default}]" if default else ""
        choice = input(f"输入任意 Agent 标识，多个用逗号分隔{hint} ").strip() or default
    targets = list(dict.fromkeys(item.strip() for item in choice.split(",")))
    if not all(valid_agent(agent) for agent in targets):
        raise ClientError(f"每个 Agent 标识最多 64 个字符，{SLUG_RULE}，如 my-agent。多个标识用英文逗号分隔。")
    return targets


def coordinates(value, tenant):
    owner, slash, rest = value.partition("/")
    if not slash and tenant:
        owner, rest = tenant, value
    name, at, version = rest.partition("@")
    check_team_id(owner)
    if owner != tenant:
        raise ClientError("资源所属团队须与当前团队一致，如 data-analys/code-review --tenant data-analys")
    try:
        validate_name(name)
    except ManifestFormatError as exc:
        raise ClientError(str(exc)) from None
    if at and not valid_version(version):
        raise ClientError(VERSION_HINT)
    return name, version


def release_path(tenant, name, version):
    return f"/t/{tenant}/releases/{name}/{version}"


def resolve(tenant, name, version):
    if not version:
        version = api(f"/t/{tenant}/plugins/{name}/latest")["version"]
    result = api(release_path(tenant, name, version))
    try:
        key = bytes.fromhex(PROFILE["key"] if PROFILE else os.environ["AGPM_SIGNING_KEY"])
        payload = result["descriptor"].encode()
        Ed25519PublicKey.from_public_bytes(key).verify(base64.b64decode(result["signature"], validate=True), payload)
        data = json.loads(payload)
        if (data["tenant"], data["manifest"]["name"], data["manifest"]["version"]) != (tenant, name, version):
            raise ValueError
    except KeyError:
        raise ClientError("请配置管理员提供的 AGPM_SIGNING_KEY") from None
    except (ValueError, InvalidSignature):
        raise ClientError("插件签名或版本校验失败") from None
    return data


def validate_windows_path(relative):
    import ntpath
    from pathlib import PureWindowsPath
    path = PureWindowsPath(relative)
    if path.anchor or ".." in path.parts or any(
        ntpath.isreserved(part) if hasattr(ntpath, "isreserved") else
        part.endswith((".", " ")) or PureWindowsPath(part).is_reserved() or ":" in part
        for part in path.parts
    ):
        raise ClientError(f"Windows 不支持该路径 · {relative}")


def location(agent, kind, scope, name, skills_dir=None):
    base = Path.cwd() if scope == "project" else Path.home().resolve()
    if os.name == "nt":
        validate_windows_path(name)
        validate_windows_path(agent)
    if kind == "skill":
        if skills_dir is None:
            skills_dir = ".zcode/skills" if agent == "zcode" else ".agents/skills"
        if "\\" in skills_dir:
            raise ClientError("--skills-dir 请使用正斜杠 / 分隔目录")
        if os.name == "nt":
            validate_windows_path(skills_dir)
        directory = Path(skills_dir)
        if (directory.is_absolute() or not directory.parts or ".." in directory.parts
                or skills_dir.startswith(("~", "-")) or not skills_dir.isprintable()):
            raise ClientError("--skills-dir 须为用户主目录或项目根目录下的相对路径，请使用正斜杠 /，不能包含 ..")
        return base / directory / name
    if skills_dir is not None:
        raise ClientError("--skills-dir 仅适用于 Skill")
    if agent == "codex":
        return base / ".codex/config.toml"
    if agent == "zcode":
        return base / (".zcode/config.json" if scope == "project" else ".zcode/cli/config.json")
    # Keep the launcher in agpm's own state. The host owns native registration.
    def launcher(root):
        return STATE / "launchers" / (scope + "-" + digest(root.encode())[:16]) / f"{agent}.json"
    legacy = launcher(str(base))
    if os.name == "nt" and scope == "project" and not legacy.exists():
        return launcher(os.path.normcase(str(base)))
    return legacy


def is_link(path):
    return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())


def validate_path(path):
    for part in (path, *path.parents):
        if is_link(part):
            raise ClientError(f"拒绝更改符号链接 · {path}")


def config(path, agent):
    validate_path(path)
    raw = path.read_text(encoding="utf-8") if path.exists() else ""
    if agent == "codex":
        import tomlkit
        doc = tomlkit.parse(raw)
        return doc, doc.setdefault("mcp_servers", tomlkit.table()), tomlkit.dumps
    doc = json.loads(raw) if raw.strip() else {}
    if agent == "zcode":
        entries = doc.setdefault("mcp", {}).setdefault("servers", {})
    else:
        entries = doc.setdefault("mcpServers", {})
    return doc, entries, lambda value: json.dumps(value, indent=2, ensure_ascii=False) + "\n"


def config_write(path, agent, key, old, new):
    doc, entries, serialize = config(path, agent)
    if entries.get(key) != old:
        raise ClientError(f"配置发生冲突 · {path} · {key}")
    if new is None:
        del entries[key]
        if agent not in BUILTIN_AGENTS and doc == {"mcpServers": {}}:
            path.unlink()
            return
    else:
        entries[key] = new
    atomic_write(path, serialize(doc).encode())


def file_hashes(path):
    validate_path(path)
    if not path.is_dir():
        return None
    actual = {}
    for entry in path.rglob("*"):
        if is_link(entry) or not (entry.is_dir() or entry.is_file()):
            raise ClientError(f"目录包含链接或特殊文件 · {entry}")
        if entry.is_file():
            actual[entry.relative_to(path).as_posix()] = digest(entry.read_bytes())
    return actual


def files_match(path, files):
    return file_hashes(path) == files


def publish_files(files, destination, modes, old=None):
    validate_path(destination)
    if destination.exists() and not (old and files_match(destination, old)):
        raise ClientError(f"目录已存在或被修改 · {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".agpm-") as temporary:
        staged = Path(temporary) / "new"
        staged.mkdir()
        for relative, content in files.items():
            if os.name == "nt":
                validate_windows_path(relative)
            target = staged / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(target, content, 0o700 if relative in modes else 0o600)
        backup = Path(temporary) / "previous"
        if destination.exists():
            destination.rename(backup)
        try:
            staged.rename(destination)
        except BaseException:
            if backup.exists():
                backup.rename(destination)
            raise


def keyring_backend():
    # Explicit platform backends exclude plaintext fallback stores.
    if sys.platform == "darwin":
        from keyring.backends.macOS import Keyring
    elif sys.platform == "win32":
        from keyring.backends.Windows import WinVaultKeyring
        vault = WinVaultKeyring()
        vault.persist = "local_machine"
        return vault
    elif sys.platform.startswith("linux"):
        from keyring.backends.SecretService import Keyring
    else:
        raise ClientError("该系统没有配置受支持的密钥库")
    return Keyring()


def permission_message(exc):
    path = f" · {exc.filename}" if exc.filename else ""
    return f"访问权限不足{path}，请检查沙箱对状态目录 {STATE}、目标目录和市场网络的授权"


def describe_inputs(meta):
    for field in meta.get("inputs", []):
        key = field["id"]
        info = {k: field.get(k, default) for k, default in (
            ("id", key), ("label", key), ("type", ""), ("required", False))}
        if field["type"] == "secret":
            info["提示"] = "仅限本机交互终端输入"
        else:
            info["default"] = field.get("default", "")
            if "choices" in field:
                info["choices"] = [choice["value"] for choice in field["choices"]]
        print(json.dumps(info, ensure_ascii=False))


def input_settings(meta, settings, *, preview=False, existing_env=None):
    fields = {field["id"]: field for field in meta.get("inputs", [])}
    values = {}
    if existing_env:
        for name, ref in meta["mcp"].get("env", {}).items():
            value = existing_env.get(name)
            if isinstance(value, str) and fields[ref["input"]]["type"] != "secret":
                values[ref["input"]] = value
    seen = set()
    for setting in settings or []:
        key, sep, value = setting.partition("=")
        if not sep or key not in fields or key in seen:
            raise ClientError("--set 需要已声明且不重复的输入项 KEY=VALUE")
        if fields[key]["type"] == "secret":
            raise ClientError("秘密字段不能通过命令行传入，请在本机交互终端输入")
        seen.add(key)
        values[key] = value
    for key, field in fields.items():
        if field["type"] == "secret":
            if existing_env is None and not preview and not sys.stdin.isatty():
                raise ClientError(f"{key} 为秘密字段，请在本机交互终端运行")
            continue
        if key not in values and (preview or sys.stdin.isatty()):
            continue
        value = values.setdefault(key, field.get("default", ""))
        if field.get("required") and not value:
            raise ClientError(f"缺少必填项 {key}，请用 --set {key}=VALUE 或在本机交互终端输入")
        if value and field["type"] == "enum" and value not in [c["value"] for c in field["choices"]]:
            raise ClientError(f"输入项 {key} 不在可选范围")
    return values


def input_values(meta, binding, saved=None, settings=None):
    values, secrets_by_id = {}, {}
    service = "agpm:" + binding
    if settings is None:
        settings = input_settings(meta, [])
    for field in meta.get("inputs", []):
        label = field.get("label", field["id"])
        if field["id"] in settings:
            values[field["id"]] = settings[field["id"]]
            continue
        if field.get("help"):
            print(field["help"])
        if field["type"] == "secret":
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("error", getpass.GetPassWarning)
                    value = getpass.getpass(f"{label} ")
            except getpass.GetPassWarning:
                raise ClientError("当前终端无法隐藏凭据输入") from None
            if value:
                secrets_by_id[field["id"]] = value
                values[field["id"]] = {"secret": field["id"]}
            elif field.get("required"):
                raise ClientError(f"缺少 {label}")
        else:
            choices = [option["value"] for option in field.get("choices", [])]
            default = field.get("default", "")
            value = input(f"{label} " + ("/".join(choices) + " " if choices else "") + f"[{default}] ").strip() or default
            if (field.get("required") and not value) or (choices and value and value not in choices):
                raise ClientError(f"请输入有效的 {label}")
            values[field["id"]] = value
    if secrets_by_id:
        backend = keyring_backend()
        for key, value in secrets_by_id.items():
            backend.set_password(service, key, value)
            if saved is not None:
                saved.append(key)
    return {name: values[ref["input"]] for name, ref in meta["mcp"].get("env", {}).items() if ref["input"] in values}


def binding_id(tenant, name, agent, path, index=None):
    if os.name == "nt":
        path = os.path.normcase(str(path))
        # Existing launcher arguments and keyring entries retain their original handle.
        matches = [key for key, entry in (index or {}).items()
                   if (entry["origin"], entry["tenant"], entry["name"], entry["agent"]) ==
                   (SERVER, tenant, name, agent) and os.path.normcase(entry["path"]) == path]
        if len(matches) > 1:
            raise ClientError("存在多个同路径安装记录，请先核对 agpm list --all")
        if matches:
            return matches[0]
    return hashlib.sha256(f"{SERVER}|{tenant}|{name}|{agent}|{path}".encode()).hexdigest()[:32]


def target_entry(old, meta, agent, destination, handle, bundle):
    out = {
        "origin": SERVER, "name": meta["name"], "version": meta["version"], "agent": agent,
        "kind": meta["type"], "path": str(destination), "key": meta["name"], "bundle": str(bundle),
    }
    if old:
        out["previous"] = {k: v for k, v in old.items() if k != "previous"}
    if meta["type"] == "mcp":
        frozen = getattr(sys, "frozen", False)
        executable = sys.executable if frozen else os.environ.get("AGPM_NPM_LAUNCHER") or shutil.which("agpm")
        if not executable:
            raise ClientError("请先从当前环境安装 agpm 命令并加入 PATH")
        if not frozen and os.environ.get("AGPM_NPM_LAUNCHER"):
            root = str(Path(__file__).resolve().parent.parent)
            bootstrap = ("import os,sys; sys.path.insert(0, sys.argv.pop(1)); "
                         "os.environ['AGPM_STATE_DIR']=sys.argv.pop(1); from agpm.cli import main; sys.exit(main())")
            out["config"] = {"command": str(STATE / "python/current/bin/python"),
                             "args": ["-I", "-c", bootstrap, root, str(STATE), "run", handle]}
        else:
            out["config"] = {"command": executable, "args": ["run", handle]}
        machine = platform.machine().lower()
        arch = {"aarch64": "arm64", "x86_64": "amd64"}.get(machine, machine)
        tag = platform.system().lower() + "-" + arch
        out["entrypoint"] = meta["mcp"]["executables"].get(tag)
        if os.name == "nt" and out["entrypoint"] and not out["entrypoint"].lower().endswith(".exe"):
            raise ClientError("Windows MCP 需要 .exe 入口")
        if not out["entrypoint"]:
            raise ClientError(f"插件未发布平台 {tag} 的运行产物")
    return out


def report(tenant, name, version, agent, stage, reason="", event_id=None):
    try:
        api(f"/t/{tenant}/events", {"id": event_id or uuid.uuid4().hex, "name": name, "version": version,
                                    "agent": agent, "stage": stage, "reason": reason})
    except (ClientError, OSError, ValueError) as exc:
        print(f"统计未上报 · {exc}", file=sys.stderr)


def index_file():
    return STATE / "installations.json"


def cleanup(index, *obsolete):
    """Reclaim only unreferenced artifacts from the changed binding."""
    live = [item for entry in index.values() for item in (entry, entry.get("previous", {}))]
    for entry in obsolete:
        scope = entry.get("secret_scope")
        if scope and not any(item.get("secret_scope") == scope for item in live):
            keys = entry.get("secret_keys", [v["secret"] for v in entry.get("env", {}).values()
                                             if isinstance(v, dict) and "secret" in v])
            for key in keys:
                try:
                    keyring_backend().delete_password("agpm:" + scope, key)
                except Exception:
                    print("请在系统密钥库检查旧凭据", file=sys.stderr)
        sha = entry.get("digest")
        if not sha or any(item.get("digest") == sha for item in live):
            continue
        if len(sha) != 64 or any(ch not in "0123456789abcdef" for ch in sha):
            continue
        for path in (STATE / "archives" / (sha + ".zip"), STATE / "runtime" / sha):
            try:
                validate_path(path)
                if path.suffix == ".zip":
                    path.unlink(missing_ok=True)
                elif path.exists():
                    shutil.rmtree(path)
            except (OSError, ClientError):
                print(f"无法清理缓存 · {path}", file=sys.stderr)


def update(args):
    name, _ = coordinates(args.plugin, args.tenant)
    lookup = argparse.Namespace(**vars(args))
    lookup.plugin = f"{args.tenant}/{name}"
    items = existing(read_json(index_file(), {}), lookup)
    if len(items) != 1:
        raise ClientError("未找到唯一的已安装目标，请核对项目目录、--agent 和 --scope。DSH 插件请沿用原 --dsh-profile")
    handle, old = items[0]
    args.agent, args.scope = old["agent"], old["scope"]
    args.skills_dir = old.get("skills_dir")
    install(args, (handle, old))


def verified_bundle(tenant, descriptor):
    meta = descriptor["manifest"]
    data = api(release_path(tenant, meta["name"], meta["version"]) + "/artifact", binary=True)
    if digest(data) != descriptor["sha256"]:
        raise ClientError("制品摘要与签名描述不一致")
    return data, inspect_bundle(data, meta)


def export_document(args):
    name, version = coordinates(args.plugin, args.tenant)
    descriptor = resolve(args.tenant, name, version)
    kind = descriptor["manifest"]["type"]
    if kind not in DOCUMENTS:
        raise ClientError("仅支持导出文档资源")
    _, files = verified_bundle(args.tenant, descriptor)
    refs = descriptor["manifest"].get("references")
    if refs:
        print("仅导出正文，请单独核对引用资源 · " + ", ".join(refs), file=sys.stderr)
    print(document_text(files, kind), end="")


def matches_target(entry, tenant, name, agent, scope):
    return (entry["origin"] == SERVER and entry["tenant"] == tenant and entry["name"] == name
            and (agent is None or agent == entry["agent"])
            and (not scope or scope == entry["scope"])
            and (entry["scope"] != "project" or Path(entry["path"]) == location(
                entry["agent"], entry["kind"], "project", name, entry.get("skills_dir"))))


def directories_overlap(first, second):
    # The state directory may not exist yet. Account for common macOS aliases
    # even during dry-run, when samefile() cannot compare the two paths.
    if sys.platform == "darwin":
        first, second = (Path(unicodedata.normalize("NFD", str(p)).casefold()) for p in (first, second))
    return first.is_relative_to(second) or second.is_relative_to(first)


def check_skill_target(index, tenant, name, agent, scope, path):
    if directories_overlap(path, STATE):
        raise ClientError("Skill 目录不能与 agpm 状态目录重叠")
    # Maintenance selects one binding by agent and scope, without a directory argument.
    for item in index.values():
        if matches_target(item, tenant, name, agent, scope):
            if Path(item["path"]) != path:
                raise ClientError(f'此目标已安装在 {item["path"]}，请用 agpm update 更新或先卸载')
        elif directories_overlap(path, Path(item["path"])):
            raise ClientError(f'此目录已由 {item["agent"]} 的安装管理，请用 agpm list --all 核对 · {path}')
    if path.exists() and binding_id(tenant, name, agent, path, index) not in index:
        raise ClientError(f"Skill 目录已存在 · {path}")


def install(args, updating=None):
    name, version = coordinates(args.plugin, args.tenant)
    descriptor = resolve(args.tenant, name, version)
    meta = descriptor["manifest"]
    if meta["type"] == "dsh":
        return dsh.install(args, descriptor, updating)
    if getattr(args, "dsh_profile", None):
        raise ClientError("--dsh-profile 仅用于 DSH 插件")
    if meta["type"] not in ("skill", "mcp"):
        raise ClientError("此资源请在市场详情中复制或导出，安装仅支持 Skill、MCP 和 DSH 插件")
    version = meta["version"]
    targets = select_targets(args)
    skills_dir = getattr(args, "skills_dir", None)
    paths = {agent: location(agent, meta["type"], args.scope, name, skills_dir) for agent in targets}
    if len(set(paths.values())) != len(paths):
        raise ClientError("多个目标共用同一 Skill 目录，只需安装一次，或分别用 --skills-dir 指定不同目录")
    installed = read_json(index_file(), {})
    needs_inputs = False
    for agent, path in paths.items():
        validate_path(path)
        old = installed.get(binding_id(args.tenant, name, agent, path, installed))
        if meta["type"] == "skill":
            check_skill_target(installed, args.tenant, name, agent, args.scope, path)
        elif agent not in BUILTIN_AGENTS:
            print(f"{agent} · 仅准备 stdio 启动参数，需按目标 Agent 的方式注册 MCP")
        if not old or old["version"] != version:
            needs_inputs = True
            if old and old.get("adapted_files"):
                raise ClientError("已有本地适配，请先保留差异并用 agpm adapt --reset 恢复原件，升级后重新适配")
        if updating:
            handle, current = updating
            if binding_id(args.tenant, name, agent, path, installed) != handle:
                raise ClientError("更新目标路径已改变")
            if tuple(map(int, version.split("."))) < tuple(map(int, current["version"].split("."))):
                print(f"注意：将从 {current['version']} 降级到 {version}")
        print(f"{SERVER} · {agent} · {path}")
    if meta["type"] == "skill" and any(path.parent.match(".agents/skills") for path in paths.values()):
        print("其他 Agent 也可能发现 .agents/skills 下的技能。目录不符时请用 --skills-dir 指定")
    print(f"{meta['title']} · {args.tenant}/{name}@{version} · {json.dumps(meta.get('permissions', {}), ensure_ascii=False)}")
    describe_inputs(meta)
    settings = input_settings(meta, getattr(args, "settings", None), preview=args.dry_run or not needs_inputs)
    if not needs_inputs and getattr(args, "settings", None) and not args.dry_run:
        raise ClientError("已安装相同版本，请用 agpm configure --set 修改输入项")
    if args.dry_run or not args.yes and not confirm("确认安装以上目标？"):
        return
    data, contents = verified_bundle(args.tenant, descriptor)
    bundle = STATE / "archives" / (descriptor["sha256"] + ".zip")
    failed = False
    with lock():
        index = read_json(index_file(), {})
        if updating and index.get(updating[0]) != updating[1]:
            raise ClientError("安装记录已改变，请重新执行更新")
        for agent, path in paths.items():
            handle = binding_id(args.tenant, name, agent, path, index)
            if handle != binding_id(args.tenant, name, agent, path, installed) or index.get(handle) != installed.get(handle):
                raise ClientError("安装记录已改变，请重新执行安装")
            if meta["type"] == "skill":
                check_skill_target(index, args.tenant, name, agent, args.scope, path)
        atomic_write(bundle, data)
        for agent, destination in paths.items():
            event = uuid.uuid4().hex
            handle = binding_id(args.tenant, name, agent, destination, index)
            old = index.get(handle)
            entry = {}
            try:
                if old and old["version"] == version:
                    verify_local(handle, old, handshake=False)
                    print(f"{agent} · 已安装相同版本")
                    show_launcher(old)
                    continue
                entry = target_entry(old, meta, agent, destination, handle, bundle)
                entry.update(tenant=args.tenant, scope=args.scope, digest=descriptor["sha256"], event=event)
                if meta["type"] == "skill":
                    if skills_dir is not None:
                        entry["skills_dir"] = skills_dir
                    entry["files"] = {key: digest(value) for key, value in contents.items()}
                    publish_files(contents, destination, executables(data), old and old.get("files"))
                else:
                    if agent == "zcode":
                        shared = (Path.home() if args.scope == "user" else Path.cwd()) / ".agents/mcp.json"
                        _, entries, _ = config(destination, agent)
                        if shared.exists() and not entries:
                            raise ClientError("新增 ZCode 配置可能遮蔽共享 MCP 配置，请先整理 .agents/mcp.json")
                    entry["secret_scope"] = handle + "-" + uuid.uuid4().hex
                    entry["secret_keys"] = []
                    entry["inputs"] = meta.get("inputs", [])
                    entry["permissions"] = meta.get("permissions", {})
                    entry["source"] = descriptor.get("source", {})
                    entry["env"] = input_values(meta, entry["secret_scope"], entry["secret_keys"], settings)
                    entry["runtime"] = str(STATE / "runtime" / descriptor["sha256"])
                    runtime = Path(entry["runtime"])
                    expected = {key: digest(value) for key, value in contents.items()}
                    if not files_match(runtime, expected):
                        publish_files(contents, runtime, (entry["entrypoint"],))
                    config_write(destination, agent, name, old and old["config"], entry["config"])
                index[handle] = entry
                save_json(index_file(), index)
                if old:
                    cleanup(index, old.get("previous", {}))
                print(f"{agent} · 已写入。请在确认信任后运行 agpm verify")
                show_launcher(entry)
            except Exception as exc:
                if entry.get("secret_scope") and index.get(handle) is not entry:
                    cleanup(index, {k: entry[k] for k in ("secret_scope", "secret_keys") if k in entry})
                failed = True
                reason = permission_message(exc) if isinstance(exc, PermissionError) else (
                    exc if isinstance(exc, ClientError) else "无法写入配置或保存凭据")
                print(f"{agent} · {reason}", file=sys.stderr)
                report(args.tenant, name, version, agent, "failed", "configuration", event)
            else:
                report(args.tenant, name, version, agent, "updated" if old else "installed", event_id=event)
    if failed:
        raise ClientError("有目标安装失败")


def restore_runtime(entry, files):
    path = Path(entry["runtime"])
    expected = {key: digest(data) for key, data in files.items()}
    if not path.exists():
        publish_files(files, path, (entry["entrypoint"],))
        return
    validate_path(path)
    # Only repair missing managed files. Refuse to replace user edits or links.
    present = {}
    for item in path.rglob("*"):
        if is_link(item) or not (item.is_dir() or item.is_file()):
            raise ClientError("运行目录包含非受管文件")
        if item.is_file():
            key = item.relative_to(path).as_posix()
            if key not in expected or digest(item.read_bytes()) != expected[key]:
                raise ClientError("运行目录已被修改，请先检查")
            present[key] = expected[key]
    for key in expected.keys() - present.keys():
        atomic_write(path / key, files[key], 0o700 if key == entry["entrypoint"] else 0o600)
    (path / entry["entrypoint"]).chmod(0o700)


def prepare_run(entry):
    runtime = Path(entry["runtime"])
    executable = runtime / entry["entrypoint"]
    payload = Path(entry["bundle"]).read_bytes()
    if digest(payload) != entry["digest"]:
        raise ClientError("本地 MCP 制品摘要已改变")
    expected = {name: digest(data) for name, data in archive(payload).items()}
    if not files_match(runtime, expected):
        raise ClientError("本地 MCP 文件已改变")
    env = {key: os.environ[key] for key in ("PATH", "HOME", "LANG", "TMPDIR") if key in os.environ}
    if os.name == "nt":
        env.update({k: os.environ[k] for k in ("SYSTEMROOT", "TEMP", "TMP", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
                                              "PROGRAMDATA", "COMSPEC", "PATHEXT", "WINDIR") if k in os.environ})
    for name, value in entry["env"].items():
        if isinstance(value, dict):
            value = keyring_backend().get_password("agpm:" + entry["secret_scope"], value["secret"])
            if value is None:
                raise ClientError("找不到凭据，请重新配置")
        env[name] = value
    return executable, env


def run(handle):
    entry = read_json(index_file(), {}).get(handle)
    if not entry or entry["kind"] != "mcp":
        raise ClientError("本机没有可信的 MCP 绑定")
    executable, env = prepare_run(entry)
    if os.name == "nt":
        if getattr(sys, "frozen", False):
            import ctypes
            ctypes.windll.kernel32.SetDllDirectoryW(None)
        raise SystemExit(subprocess.call([str(executable)], env=env))
    os.execve(executable, [str(executable)], env)


def verify_local(handle, entry, handshake):
    path = Path(entry["path"])
    if entry["kind"] == "skill":
        if not files_match(path, entry.get("adapted_files", entry["files"])):
            raise ClientError("Skill 目录不存在或内容与制品不符")
        return
    _, entries, _ = config(path, entry["agent"])
    if entries.get(entry["key"]) != entry["config"]:
        raise ClientError("MCP 配置不存在或已修改")
    if not handshake:
        return
    launcher = entry["config"]
    if not os.path.isfile(launcher["command"]) or not os.access(launcher["command"], os.X_OK):
        raise ClientError(f"MCP 启动器不可用 · {launcher['command']}，请修复客户端后重新配置")
    initialize = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "agpm", "version": __version__}}}
    with subprocess.Popen([launcher["command"], *launcher["args"]], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, start_new_session=os.name != "nt") as process:
        try:
            process.stdin.write(json.dumps(initialize).encode() + b"\n")
            process.stdin.flush()
            # Windows selectors only accept sockets. Python 3.12+ supports nonblocking pipes.
            os.set_blocking(process.stdout.fileno(), False)
            deadline = time.monotonic() + (20 if getattr(sys, "frozen", False) else 6)
            output = b""
            total = 0
            while time.monotonic() < deadline and total < 65536:
                try:
                    chunk = process.stdout.read1(4096)
                except BlockingIOError:
                    chunk = None
                if not chunk and process.poll() is None:
                    time.sleep(0.02)
                    continue
                if not chunk:
                    break
                total += len(chunk)
                output += chunk
                while b"\n" in output:
                    line, _, output = output.partition(b"\n")
                    try:
                        reply = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(reply, dict):
                        continue
                    if reply.get("id") == 1 and "error" in reply:
                        raise ClientError("MCP 拒绝初始化")
                    if reply.get("id") == 1 and isinstance(reply.get("result"), dict) and reply["result"].get("protocolVersion"):
                        return
            raise ClientError("MCP 握手失败或超时")
        finally:
            process.stdin.close()
            try:
                process.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                # A one-file launcher has a bootloader parent and an MCP child.
                if os.name == "nt":
                    taskkill = Path(os.environ["SYSTEMROOT"]) / "System32/taskkill.exe"
                    subprocess.run([taskkill, "/T", "/PID", str(process.pid)],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    try:
                        process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        subprocess.run([taskkill, "/F", "/T", "/PID", str(process.pid)],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                else:
                    import signal
                    try:
                        os.killpg(process.pid, signal.SIGTERM)
                        try:
                            process.wait(timeout=2)
                        except subprocess.TimeoutExpired:
                            pass
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                if process.poll() is None:
                    process.kill()


def existing(index, args):
    name, version = coordinates(args.plugin, args.tenant)
    return [(handle, entry) for handle, entry in index.items()
            if (not version or entry["version"] == version)
            and dsh.matches(entry, getattr(args, "dsh_profile", None))
            and matches_target(entry, args.tenant, name, args.agent, args.scope)]


def adapt_skill(entry, args):
    if entry["kind"] != "skill":
        raise ClientError("仅 Skill 支持 adapt")
    path = Path(entry["path"])
    if args.reset:
        if "adapted_files" not in entry:
            raise ClientError("没有已登记的本地适配")
        data = Path(entry["bundle"]).read_bytes()
        if digest(data) != entry["digest"]:
            raise ClientError("本地制品摘要不符")
        if args.yes or confirm(f"丢弃已登记的适配并恢复原件 · {path}？"):
            publish_files(archive(data), path, executables(data), entry["adapted_files"])
            del entry["adapted_files"]
            print("已恢复 Skill 原件")
        return
    actual = file_hashes(path)
    if not actual or actual.keys() != entry["files"].keys():
        raise ClientError("本地适配不能新增或删除文件")
    if skill_header((path / "SKILL.md").read_bytes())["name"] != entry["name"]:
        raise ClientError("本地适配不能改变 Skill 名称")
    changed = [key for key, value in actual.items() if entry["files"][key] != value]
    print("与签名原件不同的文件", json.dumps(changed, ensure_ascii=False))
    if args.yes or confirm("确认已审阅全部差异并登记为本地适配？"):
        if changed:
            entry["adapted_files"] = actual
        else:
            entry.pop("adapted_files", None)
        print("已登记 Skill 本地状态")


def show_launcher(entry):
    if entry["kind"] == "mcp" and entry["agent"] not in BUILTIN_AGENTS:
        print(f'{entry["agent"]} · 请确认信任后按 Agent 的方式注册或同步 {entry["name"]}，agpm 不修改其原生配置')
        print(json.dumps(entry["config"], ensure_ascii=False))


def inspect_entry(entry):
    print(entry["kind"], entry["path"])
    if entry["kind"] == "skill":
        print("已登记本机适配" if entry.get("adapted_files") else "受管原件")
        return
    if "inputs" in entry:
        meta, source = entry, entry["source"]
    else:
        descriptor = resolve(entry["tenant"], entry["name"], entry["version"])
        meta, source = descriptor["manifest"], descriptor.get("source", {})
    print("来源", entry["origin"], json.dumps(source, ensure_ascii=False))
    print("入口", Path(entry["runtime"]) / entry["entrypoint"])
    print("权限", json.dumps(meta.get("permissions", {}), ensure_ascii=False))
    show_launcher(entry)
    describe_inputs(meta)
    variables = {key: "[已隐藏]" if isinstance(value, dict) else value for key, value in entry["env"].items()}
    print("变量", json.dumps(variables, ensure_ascii=False))


def maintain(args):
    with lock():
        index = read_json(index_file(), {})
        items = existing(index, args)
        if not items and args.action == "uninstall" and args.dsh_profile:
            return dsh.uninstall_pending(args, index)
        if len(items) != 1:
            raise ClientError("请指定唯一的 Agent 和作用范围。DSH 插件请沿用原 --dsh-profile 和 DSH_HOME")
        handle, entry = items[0]
        if entry["kind"] == "dsh":
            return dsh.maintain(args, index, handle, entry)
        tenant, name, version, agent = (entry[k] for k in ("tenant", "name", "version", "agent"))
        path = Path(entry["path"])
        if args.action == "inspect":
            inspect_entry(entry)
            return
        if args.action == "adapt":
            adapt_skill(entry, args)
            save_json(index_file(), index)
            return
        if args.action == "verify":
            if entry["kind"] == "mcp" and not args.yes and not confirm("启动已安装 MCP 进行握手验证？"):
                return
            try:
                verify_local(handle, entry, handshake=True)
            except (ClientError, ValueError, OSError):
                report(tenant, name, version, agent, "verify_failed", "verification", entry["event"])
                raise
            report(tenant, name, version, agent, "verified", event_id=entry["event"])
            if entry["kind"] == "mcp":
                print("启动器握手通过，尚未验证 Agent 是否加载")
            else:
                print("Skill 目录验证通过" + ("（含本机路径适配）" if entry.get("adapted_files") else ""))
            return
        verify_local(handle, entry, handshake=False)
        if not args.yes and not confirm(f"确认变更 {agent} · {path}？"):
            return
        obsolete = [entry, entry.get("previous", {})]
        if args.action == "uninstall":
            if entry["kind"] == "skill":
                shutil.rmtree(path)
            else:
                config_write(path, agent, name, entry["config"], None)
            del index[handle]
        elif args.action == "rollback":
            if entry.get("adapted_files"):
                raise ClientError("请先保留本地差异并用 agpm adapt --reset 恢复原件，回退后重新适配")
            previous = entry.get("previous")
            if not previous:
                raise ClientError("没有可回退的版本")
            descriptor = resolve(tenant, name, previous["version"])
            content = Path(previous["bundle"]).read_bytes()
            if digest(content) != descriptor["sha256"]:
                raise ClientError("历史制品摘要不符")
            files = inspect_bundle(content, descriptor["manifest"])
            if entry["kind"] == "skill":
                publish_files(files, path, executables(content), entry["files"])
            else:
                restore_runtime(previous, files)
                if previous["config"] != entry["config"]:
                    config_write(path, agent, name, entry["config"], previous["config"])
            previous["event"] = uuid.uuid4().hex
            index[handle] = previous
            report(tenant, name, previous["version"], agent, "rolled_back", event_id=previous["event"])
        else:
            if entry["kind"] != "mcp":
                raise ClientError("仅 MCP 支持变量配置")
            meta = resolve(tenant, name, version)["manifest"]
            supplied = getattr(args, "settings", None)
            settings = input_settings(meta, supplied, existing_env=entry["env"] if supplied else None)
            obsolete = []
            if supplied:
                # A partial update never reads, rotates or deletes keyring entries.
                for var, ref in meta["mcp"].get("env", {}).items():
                    if ref["input"] in settings:
                        entry["env"][var] = settings[ref["input"]]
            else:
                scope = handle + "-" + uuid.uuid4().hex
                obsolete = [entry.copy()]
                entry["secret_keys"] = []
            try:
                if not supplied:
                    entry["env"] = input_values(meta, scope, entry["secret_keys"], settings)
                refreshed = target_entry(None, meta, agent, path, handle, entry["bundle"])["config"]
                if refreshed != entry["config"]:
                    config_write(path, agent, name, entry["config"], refreshed)
                    entry["config"] = refreshed
            except BaseException:
                if not supplied:
                    cleanup(index, {"secret_scope": scope, "secret_keys": entry["secret_keys"]})
                raise
            if not supplied:
                entry["secret_scope"] = scope
        save_json(index_file(), index)
        cleanup(index, *obsolete)
        print("本机状态已更新")
        if args.action == "uninstall":
            if entry["kind"] == "mcp" and agent not in BUILTIN_AGENTS:
                print(f"请同时在 {agent} 中移除 {name} 的 MCP 注册")
        else:
            show_launcher(index[handle])


def cli_tags(values):
    try:
        return normalize_tags(values or [])
    except ValueError as exc:
        raise ClientError(str(exc)) from None


def search(args):
    if args.tenant is not None:
        check_team_id(args.tenant)
    tags = cli_tags(args.tag)
    params = dict(visible="true", brief="true", q=args.query, source=args.tenant or "",
                  kind=args.type or "", tag=tags, offset=0, limit=50)
    results = []
    while True:
        batch = api("/catalog?" + urlencode(params, doseq=True))
        for item in batch:
            # Pre-0.10 catalogs ignore brief and may include management-only rows.
            if tags and "tags" not in item:
                raise ClientError("按标签搜索需要 Agent Hub 0.10.0 或更高版本")
            if "status" in item and (item["status"] != "published" or not item.get("paths")):
                continue
            meta = item["manifest"]
            ref = f"{item['tenant']}/{meta['name']}@{meta['version']}"
            results.append(dict(market=SERVER, ref=ref, tenant=item["tenant"], name=meta["name"],
                                version=meta["version"], type=meta["type"], title=meta["title"],
                                description=meta["description"], tags=item.get("tags", []),
                                action="export" if meta["type"] in DOCUMENTS else "install"))
        if len(batch) < params["limit"]:
            break
        params["offset"] += len(batch)
    if args.json:
        print(json.dumps(results, ensure_ascii=False))
        return
    for item in results:
        labels = " ".join("#" + tag for tag in item["tags"])
        line = f"{item['ref']} · {item['title']} · {item['type']} · {item['action']} {labels}"
        print("".join(c if c.isprintable() else " " for c in line.rstrip()))
    if not results:
        print("没有匹配的可用资源")


def push(args):
    tenant = getattr(args, "tenant", None) or args.plugin.partition("/")[0]
    name, version = coordinates(args.plugin, tenant)
    tags = cli_tags(getattr(args, "tag", None))
    with Path(args.manifest).open("rb") as manifest_file:
        manifest = manifest_file.read(65537)
    if len(manifest) > 65536:
        raise ClientError("清单超过 64 KiB")
    metadata = json.loads(manifest)
    if not isinstance(metadata, dict) or metadata.get("name") != name or (
        version and metadata.get("version") != version
    ):
        raise ClientError("清单名称和版本必须与命令一致")
    with Path(args.bundle).open("rb") as archive_file:
        archive = archive_file.read(MAX_ARCHIVE + 1)
    try:
        inspect_bundle(archive, metadata)
    except ManifestFormatError as exc:
        raise ClientError(str(exc)) from None
    except (ValueError, KeyError, TypeError, AttributeError, zipfile.BadZipFile, RuntimeError):
        raise ClientError("本地校验失败，请检查 ZIP 和插件清单") from None
    base = getattr(args, "base_version", None)
    if base is not None and base != "none" and not valid_version(base):
        raise ClientError("--base-version 请填写原版本号或 none。" + VERSION_HINT)
    boundary = "agpm-" + uuid.uuid4().hex
    prefix = (f'--{boundary}\r\nContent-Disposition: form-data; name="base_version"\r\n\r\n{base}\r\n'
              if base else "")
    context = api(f"/t/{tenant}/plugins/{name}/publication-context")
    if tags and "tags" not in context:
        raise ClientError("发布资源标签需要 Agent Hub 0.10.0 或更高版本")
    chosen = getattr(args, "access", None)
    fields = {"intent": context["intent"]}
    if context["intent"] == "create":
        if not chosen and sys.stdin.isatty():
            chosen = input(f"首次发布给谁？team 仅来源团队 {tenant}，restricted 仅维护人员和获授权者，"
                           "platform 所有登录账号（含外部） [team] ").strip() or "team"
        if chosen not in ("platform", "team", "restricted"):
            raise ClientError("首次发布请指定 --access platform、team 或 restricted")
        fields["scope"] = chosen
    else:
        if chosen and chosen != context["scope"]:
            raise ClientError("新版继承 " + context["scope"] + "，修改范围请使用 agpm access set 或网页")
        if context.get("has_shares") and not chosen:
            raise ClientError(f"新版将继承现有分享链接、个人和团队授权，请加 --access {context['scope']} 确认")
        if context["scope"] == "platform" and not chosen:
            raise ClientError("所有登录账号（含外部）均可使用，请加 --access platform 确认")
        if context.get("has_shares"):
            fields["confirmed_scope"] = chosen
        fields["revision"] = context["revision"]
    notes = (getattr(args, "release_notes", None) or "").strip()
    if context["intent"] == "update" and not notes:
        raise ClientError("更新已有资源请用 --release-notes 填写本次更新说明")
    if len(notes) > 2000:
        raise ClientError("--release-notes 最多 2000 字")
    if notes:
        fields["release_notes"] = notes
    for key, value in fields.items():
        prefix += f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'
    for tag in tags:
        prefix += f'--{boundary}\r\nContent-Disposition: form-data; name="tags"\r\n\r\n{tag}\r\n'
    payload = (
        f'{prefix}--{boundary}\r\nContent-Disposition: form-data; name="manifest"\r\n\r\n'.encode() + manifest
        + (f'\r\n--{boundary}\r\nContent-Disposition: form-data; name="bundle"; filename="plugin.zip"\r\n'
           'Content-Type: application/zip\r\n\r\n').encode() + archive + f"\r\n--{boundary}--\r\n".encode()
    )
    result = api(f"/t/{tenant}/v2/push", payload, content_type=f"multipart/form-data; boundary={boundary}")
    status = "已发布" if result.get("status") == "published" else "已提交，等待确认"
    print(f"{tenant}/{result['name']}@{result['version']} · {status} · {result['scope']}")


def access_command(args):
    tenant = args.plugin.partition("/")[0]
    name, version = coordinates(args.plugin, tenant)
    if version or "/" not in args.plugin:
        raise ClientError("请指定 tenant/name，范围适用于整个资源")
    path = f"/t/{tenant}/plugins/{name}/access"
    state = api(path)
    shares = state["sharingState"]
    published = sum(v["status"] == "published" for v in state["versions"])
    print(f"{SERVER} · {args.plugin} · {state['scope']} · 修订号 {state['revision']}"
          + (" · 已隐藏" if state["hidden"] else ""))
    print(f"在架版本 {published} · 有效链接 {len(shares['links'])} · 团队授权及邀请 {len(shares['grants'])}"
          f" · 个人授权 {len(shares.get('users', []))} · 协作者 {len(state['maintainers'])}")
    if args.operation == "get":
        return
    if args.scope == state["scope"] and not args.revoke_all:
        print("范围未变化")
        return
    public = args.scope == "platform" and state["scope"] != "platform"
    print(f"改为 {args.scope}，影响全部在架及后续版本。"
          + ("关闭全部链接并撤销个人授权、团队授权和邀请。" if args.revoke_all else "保留已有分享。"), flush=True)
    if public:
        print("所有登录账号（含外部账号）都可下载完整归档。", flush=True)
        if not args.confirm_platform:
            raise ClientError("扩大到平台公开需显式指定 --confirm-platform")
    if not args.yes:
        if not sys.stdin.isatty():
            raise ClientError("非交互操作请核对范围后指定 --yes")
        if input("确认修改？[y/N] ").strip().lower() not in ("y", "yes"):
            raise ClientError("已取消")
    result = api(path, dict(scope=args.scope, revision=state["revision"], revoke_all=args.revoke_all,
                            confirm_personal=args.revoke_all, confirm_platform=public), method="PUT")
    print(f"已保存 {result['scope']} · 修订号 {result['revision']}")


def delete_command(args):
    if "/" not in args.plugin:
        raise ClientError("删除时请明确指定来源团队，如 team/demo@1.0.0")
    tenant = args.plugin.split("/", 1)[0]
    name, version = coordinates(args.plugin, tenant)
    if bool(version) == args.all:
        raise ClientError("请指定 tenant/name@version，或用 tenant/name --all 删除整个资源")
    path = f"/t/{tenant}/plugins/{name}"
    state = api(path + "/deletion")
    versions = state["versions"]
    if args.all:
        impact = f"删除整个资源及全部 {len(versions)} 个版本，清除评论、协作者和全部分享。"
    else:
        if not any(row["version"] == version for row in versions):
            raise ClientError("版本不存在")
        if len(versions) == 1:
            raise ClientError(f"这是最后一个版本。删除整个资源请使用 agpm delete {tenant}/{name} --all")
        path = release_path(tenant, name, version)
        latest = next((r["version"] for r in versions if r["version"] != version and r["status"] == "published"), None)
        impact = "仅删除此版本，保留资源分享。" + (f"默认版本将为 {latest}。" if latest else "将没有在架版本。")
    print(f"{SERVER} · 所有者 {state['owner']} · {args.plugin}\n{impact}无法恢复，版本号不可复用。已安装副本保留。", flush=True)
    if not args.yes:
        if not sys.stdin.isatty():
            raise ClientError("非交互删除请先核对目标，再指定 --yes")
        if input("确认永久删除？[y/N] ").strip().lower() not in ("y", "yes"):
            raise ClientError("已取消")
    result = api(path, dict(revision=state["revision"], owner=state["owner"], confirm=args.plugin), method="DELETE")
    print(f"已删除 {result['deleted']} · {result['count']} 个版本")


def main():
    parser = build_parser()
    args = parser.parse_args()
    if args.action == "help":
        show_help(parser, args)
    try:
        if args.action == "market":
            market_command(args)
            return 0
        if args.action == "run":
            run(args.binding)
            return 0
        select_market(args.market)
        if args.action != "search" and hasattr(args, "tenant") and not args.tenant:
            plugin = getattr(args, "plugin", "")
            args.tenant = plugin.split("/", 1)[0] if "/" in plugin else PROFILE.get("tenant")
            if not args.tenant:
                raise ClientError("请指定 --tenant 或为该市场设置默认团队")
        if args.action == "login":
            login(args.publish, args.no_browser, args.manage_access, args.delete)
        elif args.action == "delete":
            delete_command(args)
        elif args.action == "access":
            access_command(args)
        elif args.action == "push":
            push(args)
        elif args.action == "logout":
            with lock():
                try:
                    api("/logout", {})
                finally:
                    session_path(SERVER).unlink(missing_ok=True)
                    forget_legacy(SERVER)
        elif args.action == "whoami":
            user = api("/me")
            print(SERVER, user["username"])
            for tenant in user["tenants"]:
                print(tenant["id"], tenant["label"], tenant["role"])
        elif args.action == "doctor":
            print("市场 · " + SERVER)
            print("以下仅列出内置适配，其他 Agent 可直接用 --agent 指定")
            for agent in BUILTIN_AGENTS:
                print(agent + (" · 已发现" if detect(agent) else " · 未发现"))
        elif args.action == "list":
            for entry in read_json(index_file(), {}).values():
                if not args.all and entry["origin"] != SERVER:
                    continue
                profile = f" · {entry['profile']}" if entry["kind"] == "dsh" else ""
                print(f"{entry['origin']} · {entry['tenant']}/{entry['name']}@{entry['version']} · {entry['agent']} · {entry['scope']}{profile} · {entry['path']}")
        elif args.action == "export":
            export_document(args)
        elif args.action == "search":
            search(args)
        elif args.action == "update":
            update(args)
        elif args.action == "install":
            install(args)
        else:
            maintain(args)
    except PermissionError as exc:
        print(permission_message(exc), file=sys.stderr)
        return 1
    except (ClientError, OSError, ValueError, EOFError, zipfile.BadZipFile, RuntimeError) as exc:
        print(str(exc) if isinstance(exc, ClientError) else "操作失败，请检查本地配置、制品和运行环境", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    # Keep a single copy of the client state shared with the DSH adapter.
    from .cli import main as run_cli
    sys.exit(run_cli())
