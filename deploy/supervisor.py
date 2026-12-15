"""Single-node Linux release supervisor. Runs under a dedicated, non-root systemd user."""
import argparse
import base64
import errno
import fcntl
import hashlib
import io
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import signal
import sqlite3
import ssl
import stat
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from urllib.parse import urlsplit

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


class RestartDownload(ValueError):
    pass


class StaleTarget(ValueError):
    pass


def failure_reason(error):
    # Only expose known messages. URLs and subprocess output can contain secrets.
    if isinstance(error, InterruptedError):
        return "操作因服务停止而中断，请重试"
    if isinstance(error, httpx.HTTPStatusError):
        return f"发布服务器返回 HTTP {error.response.status_code}，请检查发布地址、访问权限和请求限额"
    if isinstance(error, (httpx.TimeoutException, subprocess.TimeoutExpired)):
        return "操作超时，请检查网络和软件源后重试"
    if isinstance(error, httpx.HTTPError):
        return "无法完成下载，请检查网络、代理和证书"
    if isinstance(error, InvalidSignature):
        return "发布签名无效，请核对发布公钥和来源"
    if isinstance(error, PermissionError):
        return "文件访问被拒绝，请检查升级器账号权限"
    if isinstance(error, OSError) and error.errno == errno.ENOSPC:
        return "磁盘空间不足，请清理后重试"
    if isinstance(error, subprocess.CalledProcessError):
        reasons = {b"ProxyError": "代理连接失败", b"CERTIFICATE_VERIFY_FAILED": "证书验证失败",
                   b"No matching distribution": "软件源没有兼容的依赖包", b"Read timed out": "软件源响应超时",
                   b"No space left on device": "磁盘空间不足", b"Permission denied": "安装目录权限不足"}
        return next((msg for key, msg in reasons.items() if key in (error.stderr or b"")),
                    f"安装命令退出码 {error.returncode}，请检查 Python 环境和软件源")
    if isinstance(error, (KeyError, json.JSONDecodeError)):
        return "发布信息不完整或格式错误，请核对发布文件"
    return {"Release digest mismatch": "安装包 SHA-256 校验不一致，请核对发布文件",
            "Invalid download range": "发布服务器返回的续传范围不正确，请重新检查更新",
            "Unexpected download encoding": "下载编码不支持安全续传，请检查代理",
            "Invalid download cache": "下载缓存文件异常，请检查升级目录",
            "Invalid release": "发布信息与仓库不符或格式错误",
            "Release exceeds limit": "发布文件超过大小限制",
            "Unexpected redirect": "下载地址跳转到不受信任的站点",
            "Too many redirects": "下载地址重定向次数过多",
            "Insufficient space for snapshot and recovery": "备份和恢复所需磁盘空间不足",
            "Health check failed": "目标版本未通过健康检查，请核对当前版本和服务日志"
            }.get(str(error), f"{type(error).__name__}，请查看升级器日志")


def sync_directory(directory):
    fd = os.open(directory, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def save(path, value):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        stream.write(json.dumps(value).encode())
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(stream.name, path)
    sync_directory(path.parent)


def verify(payload, key, repo):
    envelope = json.loads(payload)
    raw = base64.b64decode(envelope["payload"], validate=True)
    key.verify(base64.b64decode(envelope["signature"], validate=True), raw)
    info = json.loads(raw)
    if (info["repo"] != repo or not re.fullmatch(r"(0|[1-9]\d{0,8})(\.(0|[1-9]\d{0,8})){2}", info["version"])
            or not re.fullmatch("[0-9a-f]{40}", info["commit"])
            or not re.fullmatch("[0-9a-f]{64}", info["sha256"])
            or type(info["build"]) is not int or info["build"] < 1
            or not isinstance(info["notes"], str) or len(info["notes"]) > 4000):
        raise ValueError("Invalid release")
    return info


def newer(candidate, current):
    return (candidate["build"] > current["build"]
            and tuple(map(int, candidate["version"].split("."))) >= tuple(map(int, current["version"].split("."))))


def snapshot(source, destination):
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src, \
            closing(sqlite3.connect(destination)) as dest:
        src.backup(dest)
        if dest.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("Database check failed")


class Supervisor:
    def __init__(self):
        self.root = Path(os.environ["AGPM_UPDATE_DIR"]).resolve()
        self.data = Path(os.environ["AGPM_DATA"]).resolve()
        self.db = self.data / "market.sqlite3"
        if self.data == self.root or self.data.is_relative_to(self.root):
            raise ValueError("Keep the database outside the deployment directory")
        self.repo = os.getenv("AGPM_UPDATE_REPO", "DeanWanghewei/agent-plugin-market")
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", self.repo):
            raise ValueError("Invalid repository")
        self.key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(os.environ["AGPM_UPDATE_PUBLIC_KEY"]))
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.lock = (self.root / "lock").open("a")
        fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.path = self.root / "state.json"
        self.request = self.root / "request.json"
        self.guard = self.root / "maintenance"
        self.port = int(os.getenv("AGPM_PORT", "8000"))
        self.configure_listener()
        self.state = json.loads(self.path.read_bytes()) if self.path.exists() else {"history": []}
        self.child = None
        self.stopping = False

    def configure_listener(self):
        self.host = "127.0.0.1"
        self.tls_args = []
        self.health_cert = None
        if any(name in os.environ for name in ("AGPM_UPDATE_TLS_IP", "AGPM_UPDATE_TLS_CERT", "AGPM_UPDATE_TLS_KEY")):
            ip = ipaddress.IPv4Address(os.environ["AGPM_UPDATE_TLS_IP"])
            if ip.is_unspecified or ip.is_multicast:
                raise ValueError("A specific local IPv4 address is required")
            self.host = str(ip)
            cert, key = (os.environ["AGPM_UPDATE_TLS_" + field] for field in ("CERT", "KEY"))
            if not all(Path(p).is_absolute() and Path(p).is_file() for p in (cert, key)):
                raise ValueError("TLS certificate and key must be absolute file paths")
            self.health_cert = cert
            self.health_name = urlsplit(os.environ["AGPM_ORIGIN"]).hostname or self.host
            ssl.create_default_context(cafile=cert)
            self.tls_args = ["--ssl-certfile", cert, "--ssl-keyfile", key, "--no-proxy-headers"]

    def progress(self, stage, **details):
        if self.state.get("busy"):
            self.state["progress"] = dict(stage=stage, **details)
            save(self.path, self.state)

    def fetch(self, endpoint, limit, binary=False, *, digest=None):
        if digest is None:
            with io.BytesIO() as data:
                return self.download(endpoint, limit, binary, data, None)

        # The supervisor lock serializes writers. Keep only the selected signed artifact.
        if not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError("Invalid release")
        path = self.root / f"wheel-{digest}.part"
        for other in self.root.glob("wheel-*.part"):
            if other != path and re.fullmatch(r"wheel-[0-9a-f]{64}\.part", other.name) and other.is_file():
                other.unlink()
        fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        with os.fdopen(fd, "r+b") as data:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
                raise ValueError("Invalid download cache")
            if st.st_size > limit:
                data.truncate(0)
            elif st.st_size and hashlib.file_digest(data, "sha256").hexdigest() == digest:
                # A previous process may have received the last byte before exiting.
                data.seek(0)
                payload = data.read(limit + 1)
                path.unlink()
                return payload
            try:
                result = self.download(endpoint, limit, binary, data, digest)
            except httpx.HTTPError:
                self.progress("正在下载安装包", downloaded=data.seek(0, os.SEEK_END))
                raise
            except ValueError:
                path.unlink(missing_ok=True)
                raise
            path.unlink()
            return result

    def download(self, endpoint, limit, binary, data, digest):
        retries = 4
        for attempt in range(retries + 1):
            if self.stopping:
                raise InterruptedError()
            offset = data.seek(0, os.SEEK_END) if digest else 0
            if digest:
                self.progress("正在续传安装包" if offset else "正在下载安装包", downloaded=offset)
            elif attempt:
                self.progress("正在检查版本和签名")
            try:
                self.transfer(endpoint, limit, binary, data, offset, bool(digest))
                data.seek(0)
                payload = data.read(limit + 1)
                if len(payload) > limit:
                    raise ValueError("Release exceeds limit")
                if offset and hashlib.sha256(payload).hexdigest() != digest:
                    raise RestartDownload("Release digest mismatch")
                return payload
            except RestartDownload:
                reason = "续传校验失败"
                data.truncate(0)
                if attempt == retries:
                    raise
            except httpx.HTTPStatusError as error:
                status = error.response.status_code
                reason = f"HTTP {status}"
                if status not in (408, 429, 500, 502, 503, 504) or attempt == retries:
                    raise
            except httpx.TransportError as error:
                reason = "网络超时" if isinstance(error, httpx.TimeoutException) else "连接中断"
                if attempt == retries:
                    raise
            delay = 2 ** (attempt + 1)
            details = {"downloaded": data.seek(0, os.SEEK_END)} if digest else {}
            step = "下载安装包" if digest else "检查版本和签名"
            self.progress(f"{step} · {reason}，{delay} 秒后重试（{attempt + 1}/{retries}）", **details)
            if not self.stopping:
                time.sleep(delay)

    def transfer(self, endpoint, limit, binary, data, offset, track):
        # Obtain a fresh signed URL on every attempt. Only range headers cross hosts.
        transfer_headers = {"Accept-Encoding": "identity"}
        if offset:
            transfer_headers["Range"] = f"bytes={offset}-"
        headers = dict(transfer_headers, Accept="application/octet-stream" if binary else "application/vnd.github+json")
        if token := os.getenv("AGPM_UPDATE_TOKEN_FILE"):
            headers["Authorization"] = "Bearer " + Path(token).read_text().strip()
        url = f"https://api.github.com/repos/{self.repo}/releases/{endpoint}"
        with httpx.Client(timeout=30, trust_env=True) as client:
            for _ in range(4):
                with client.stream("GET", url, headers=headers) as result:
                    if result.is_redirect:
                        url = result.headers["Location"]
                        target = urlsplit(url)
                        if target.scheme != "https" or not (target.hostname or "").endswith(".githubusercontent.com"):
                            raise ValueError("Unexpected redirect")
                        headers = transfer_headers
                        continue
                    if offset and result.status_code == 416:
                        raise RestartDownload("Invalid download range")
                    result.raise_for_status()
                    if result.headers.get("content-encoding", "identity").lower() != "identity":
                        raise ValueError("Unexpected download encoding")
                    length = result.headers.get("content-length", "")
                    total = int(length) if re.fullmatch(r"[0-9]{1,10}", length) else None
                    if result.status_code == 206:
                        match = re.fullmatch(r"bytes (\d{1,10})-(\d{1,10})/(\d{1,10})",
                                             result.headers.get("content-range", ""))
                        if not offset or not match:
                            raise RestartDownload("Invalid download range")
                        start, end, size = map(int, match.groups())
                        if start != offset or end < start or end != size - 1 or total not in (None, size - start):
                            raise RestartDownload("Invalid download range")
                        total = size
                    elif result.status_code == 200:
                        # Some mirrors ignore Range. Never append a full response.
                        offset = 0
                        data.seek(0)
                        data.truncate()
                    else:
                        raise ValueError("Invalid download range")
                    if total is not None and total > limit:
                        raise ValueError("Release exceeds limit")
                    next_report = 0
                    for chunk in result.iter_bytes():
                        if self.stopping:
                            raise InterruptedError()
                        if data.tell() + len(chunk) > limit:
                            raise ValueError("Release exceeds limit")
                        data.write(chunk)
                        if track and time.monotonic() >= next_report:
                            self.progress("正在续传安装包" if offset else "正在下载安装包",
                                          downloaded=data.tell(), total=total)
                            next_report = time.monotonic() + 0.5
                    if total is not None and data.tell() != total:
                        raise httpx.RemoteProtocolError("Incomplete download")
                    return
        raise ValueError("Too many redirects")

    def latest(self):
        release = json.loads(self.fetch("latest", 2**20))
        assets = {a["name"]: f'assets/{int(a["id"])}' for a in release["assets"]}
        info = verify(self.fetch(assets["release.json"], 32768, True), self.key, self.repo)
        return info, assets[f'agent_hub_market-{info["version"]}-py3-none-any.whl']

    def prepare(self, info, asset):
        wheel = self.fetch(asset, 256 * 2**20, True, digest=info["sha256"])
        self.progress("正在校验安装包", downloaded=len(wheel), total=len(wheel))
        if hashlib.sha256(wheel).hexdigest() != info["sha256"]:
            raise ValueError("Release digest mismatch")
        directory = Path(tempfile.mkdtemp(prefix="build-", dir=self.root))
        try:
            (directory / ".agent-hub-slot").touch()
            package = directory / f'agent_hub_market-{info["version"]}-py3-none-any.whl'
            package.write_bytes(wheel)
            env = {"HOME": str(directory), "PATH": "/usr/local/bin:/usr/bin:/bin"}
            env.update({k: os.environ[k] for k in ("PIP_INDEX_URL", "PIP_FIND_LINKS", "HTTPS_PROXY",
                                                   "NO_PROXY", "SSL_CERT_FILE", "PIP_CERT") if os.getenv(k)})
            if "SSL_CERT_FILE" in env:
                env.setdefault("PIP_CERT", env["SSL_CERT_FILE"])
            env["PIP_CONFIG_FILE"] = os.devnull
            for cmd in ([sys.executable, "-I", "-m", "venv", str(directory)],
                        [str(directory / "bin/python"), "-I", "-m", "pip", "--no-input", "install",
                         "--only-binary=:all:", "--no-cache-dir", f"{package}[server]"]):
                self.progress("正在创建安装环境" if cmd[3] == "venv" else "正在安装服务和依赖",
                              packageSize=len(wheel))
                result = subprocess.run(cmd, env=env, timeout=600, cwd=directory,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                if result.returncode:
                    # Never log pip output verbatim: URLs can include credentials.
                    reasons = ("CERTIFICATE_VERIFY_FAILED", "ProxyError", "No matching distribution",
                               "No space left on device", "Permission denied", "Read timed out")
                    reason = next((r for r in reasons if r.encode() in result.stderr), "installation failed")
                    print(f"{cmd[3]} exited {result.returncode}: {reason}", file=sys.stderr)
                    result.check_returncode()
            package.unlink()
            return dict(info, slot=directory.name)
        except Exception:
            shutil.rmtree(directory)
            raise

    def start(self, release):
        if self.db.exists() and tuple(map(int, release["version"].split("."))) < (0, 2, 11):
            with closing(sqlite3.connect(self.db.as_uri() + "?mode=ro", uri=True)) as db:
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='plugin_access'").fetchone():
                    raise RuntimeError("旧版服务无法执行当前数据库的资源访问策略")
        env = {k: v for k, v in os.environ.items() if not k.startswith("AGPM_UPDATE_")}
        env.update(AGPM_DATA=str(self.data), AGPM_UPDATE_DIR=str(self.root),
                   AGPM_RUNNING_COMMIT=release["commit"])
        self.child = subprocess.Popen([str(self.root / release["slot"] / "bin/python"), "-I", "-m", "uvicorn",
                                      "agpm.server:app", "--host", self.host, "--port", str(self.port),
                                      "--no-access-log", *self.tls_args], env=env, cwd=self.root)

    def stop(self):
        if self.child and self.child.poll() is None:
            self.child.terminate()
            try:
                self.child.wait(timeout=45)
            except subprocess.TimeoutExpired:
                self.child.kill()
                self.child.wait()
        self.child = None

    def healthy(self, release):
        scheme = "https" if self.tls_args else "http"
        verify = ssl.create_default_context(cafile=self.health_cert) if self.health_cert else True
        options = {"extensions": {"sni_hostname": self.health_name}} if self.health_cert else {}
        with httpx.Client(timeout=2, trust_env=False, verify=verify) as client:
            for _ in range(60):
                if self.child.poll() is not None:
                    return False
                try:
                    reply = client.get(f"{scheme}://{self.host}:{self.port}/api/health", **options)
                    if reply.status_code == 200 and reply.json() == {
                            "version": release["version"], "commit": release["commit"], "ready": True}:
                        return True
                except (httpx.HTTPError, ValueError):
                    pass
                time.sleep(.5)
        return False

    def record(self, message):
        self.state["history"] = [dict(at=int(time.time()), message=message,
                                      actor=self.state.get("actor", "system"))] + self.state["history"][:19]
        save(self.path, self.state)

    def recover(self):
        if self.guard.exists():
            # An uncommitted trial never accepts traffic. Replay is safe after a crash.
            if backup := self.state.get("backup"):
                # Trial is stopped. Never open the possibly damaged database.
                with tempfile.TemporaryDirectory(dir=self.data) as tmp:
                    restored = Path(tmp) / self.db.name
                    snapshot(self.root / backup, restored)
                    for suffix in ("-wal", "-shm", "-journal"):
                        Path(str(self.db) + suffix).unlink(missing_ok=True)
                    os.replace(restored, self.db)
                    sync_directory(self.data)
                del self.state["backup"]
                self.record("升级中断或健康检查失败，已恢复数据库与原版本")
            self.guard.unlink()

    def check_space(self):
        required = sum(p.stat().st_size for p in (self.db, Path(str(self.db) + "-wal")) if p.exists())
        same_device = self.root.stat().st_dev == self.data.stat().st_dev
        if (shutil.disk_usage(self.root).free < (2 if same_device else 1) * required + 128 * 2**20
                or shutil.disk_usage(self.data).free < required + 128 * 2**20):
            raise OSError("Insufficient space for snapshot and recovery")

    def backup(self):
        path = self.root / f"backup-{time.time_ns()}.sqlite3"
        try:
            snapshot(self.db, path)
        except Exception:
            for suffix in ("", "-wal", "-shm", "-journal"):
                Path(str(path) + suffix).unlink(missing_ok=True)
            raise
        return path.name

    def cleanup(self):
        backups = sorted((p for p in self.root.glob("backup-*.sqlite3")
                          if re.fullmatch(r"backup-[0-9]+\.sqlite3", p.name)), reverse=True)
        for path in backups[3:]:
            if path.name != self.state.get("backup"):
                for suffix in ("", "-wal", "-shm", "-journal"):
                    Path(str(path) + suffix).unlink(missing_ok=True)
        keep = {self.state.get(field, {}).get("slot") for field in ("current", "previous")}
        for path in self.root.glob("build-*"):
            if (path.name not in keep and re.fullmatch(r"build-[a-z0-9_]{8}", path.name)
                    and not path.is_symlink() and (path / ".agent-hub-slot").is_file()):
                shutil.rmtree(path, ignore_errors=True)

    def switch(self, target):
        old = self.state["current"]
        self.progress("正在检查备份空间")
        self.check_space()
        if self.state.get("busy"):
            self.progress("即将重启服务")
            time.sleep(2)  # Give the polling page time to display the interruption warning.
        self.stop()
        try:
            self.progress("正在备份数据库")
            backup = self.backup()
            self.guard.touch()
            self.state["backup"] = backup
            save(self.path, self.state)
            self.progress("正在启动目标版本并检查服务")
            self.start(target)
            if not self.healthy(target):
                raise RuntimeError("Health check failed")
            updated = dict(self.state, current=target, previous=old,
                           available=bool(self.state.get("latest") and newer(self.state["latest"], target)))
            del updated["backup"]
            save(self.path, updated)
            self.state = updated
        except Exception:
            self.stop()
            self.state = json.loads(self.path.read_bytes())
            self.cleanup()
            self.recover()
            self.start(self.state["current"])
            raise
        self.guard.unlink()
        self.record(f'已切换至 {target["version"]} · {target["commit"][:10]}')
        self.cleanup()

    def handle(self, job):
        action = job["action"]
        current = self.state["current"]
        if action == "rollback":
            target = self.state["previous"]
            if job["release"] != target:
                raise StaleTarget("Stale target")
            self.switch(target)
            return
        info, asset = self.latest()
        self.state.update(latest=info, checked=int(time.time()), repo=self.repo,
                          available=newer(info, current), error="")
        save(self.path, self.state)
        if action == "install":
            if not newer(info, current) or info != job["release"]:
                raise StaleTarget("Stale target")
            self.progress("正在检查磁盘空间")
            self.check_space()
            try:
                self.switch(self.prepare(info, asset))
            finally:
                self.cleanup()

    def shutdown(self, signum, frame):
        self.stopping = True

    def run(self):
        signal.signal(signal.SIGTERM, self.shutdown)
        signal.signal(signal.SIGINT, self.shutdown)
        try:
            self.serve()
        finally:
            self.stop()

    def serve(self):
        self.cleanup()
        self.recover()
        if self.state.get("busy"):
            self.request.unlink(missing_ok=True)
            self.state["busy"] = False
            self.state.pop("progress", None)
            self.state["error"] = "上次操作中断，请核对当前版本"
            self.record(self.state["error"])
        self.start(self.state["current"])
        while not self.stopping and self.child.poll() is None:
            manual = self.request.exists()
            if manual or time.time() - self.state.get("attempt", 0) >= 21600:
                job = json.loads(self.request.read_bytes()) if manual else {"action": "check"}
                self.state.update(busy=True, actor=job.get("actor", "system"), attempt=int(time.time()))
                self.state.pop("result", None)
                self.progress("正在准备回退" if job["action"] == "rollback" else "正在检查版本和签名")
                try:
                    self.handle(job)
                    if manual:
                        self.state["result"] = {"check": "已完成更新检查", "install": "升级成功，服务已恢复",
                                                "rollback": "回退成功，服务已恢复"}[job["action"]]
                    self.state["error"] = ""
                except StaleTarget:
                    self.state["error"] = ""
                    self.state["result"] = "目标版本已变化，请核对最新版本后重新确认"
                    self.record(self.state["result"])
                except Exception as error:
                    if self.guard.exists() or self.child is None:
                        raise
                    progress = self.state["progress"]
                    stage = progress["stage"].removeprefix("正在")
                    self.state["error"] = f"{stage}失败 · {failure_reason(error)}"
                    if isinstance(error, httpx.HTTPError) and progress.get("downloaded"):
                        saved = progress["downloaded"] / 2**20
                        self.state["error"] += f"。已保留约 {saved:.2f} MiB，再次升级同一安装包时将尝试续传"
                    self.record(self.state["error"])
                finally:
                    if manual:
                        self.request.unlink(missing_ok=True)
                self.state["busy"] = False
                self.state.pop("progress", None)
                save(self.path, self.state)
            time.sleep(2)
        if not self.stopping:
            raise RuntimeError("Market exited")


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("--bootstrap", action="store_true")
    opts = parser.parse_args()
    worker = Supervisor()
    if opts.bootstrap:
        if worker.path.exists():
            sys.exit(0)
        try:
            worker.cleanup()
            info, asset = worker.latest()
            worker.state["current"] = worker.prepare(info, asset)
            if worker.db.exists():
                worker.check_space()
                worker.backup()
            worker.record("初始化完成")
        except Exception as error:
            # A download error may include the private asset's signed URL.
            sys.exit(f"Bootstrap failed: {type(error).__name__}")
    else:
        worker.run()
