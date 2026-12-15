import base64
from contextlib import closing
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from agpm import __version__, updates
from deploy.supervisor import Supervisor, failure_reason, newer, save, snapshot, verify


class Updates(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.key = Ed25519PrivateKey.generate()
        env = patch.dict(os.environ, AGPM_DATA=tmp.name, AGPM_UPDATE_DIR=tmp.name + "/releases",
                         AGPM_UPDATE_PUBLIC_KEY=self.key.public_key().public_bytes_raw().hex(),
                         AGPM_RUNNING_COMMIT="a"*40, AGPM_SUPER_ADMINS="admin", AGPM_SSO_HOST="",
                         AGPM_ORIGIN="http://127.0.0.1:8000",
                         AGPM_DEV_USERS='{"admin":"test-a","member":"test-b"}')
        env.start()
        self.addCleanup(env.stop)
        w = self.worker = Supervisor()
        self.addCleanup(w.lock.close)
        self.old = dict(version=__version__, build=1, commit="a"*40, sha256="a"*64, repo=w.repo, notes="old")
        self.new = dict(self.old, build=2, commit="b"*40, sha256="b"*64, notes="new")
        w.state.update(current=self.old, latest=self.new, available=True)
        save(w.path, w.state)

    def mock_downloads(self, handler):
        client = httpx.Client
        self.enterContext(patch("deploy.supervisor.httpx.Client",
                                side_effect=lambda **kw: client(transport=httpx.MockTransport(handler))))
        self.worker.state["busy"] = True
        return self.enterContext(patch("deploy.supervisor.time.sleep"))

    def test_timeout_resumes_across_fresh_redirect_without_credentials(self):
        class Broken(httpx.SyncByteStream):
            def __iter__(self):
                yield b"abc"
                raise httpx.ReadTimeout("secret")

        seen = []
        def serve(request):
            seen.append(request.headers.get("Range"))
            self.assertEqual(request.headers["Accept-Encoding"], "identity")
            if request.url.host == "api.github.com":
                self.assertIn("Authorization", request.headers)
                return httpx.Response(302, headers={"Location": f"https://assets.githubusercontent.com/{len(seen)}"})
            self.assertNotIn("Authorization", request.headers)
            if len(seen) == 2:
                return httpx.Response(200, stream=Broken(), headers={"Content-Length":"6"})
            self.assertEqual(request.url.path, "/3")
            return httpx.Response(206, content=b"def", headers={"Content-Range":"bytes 3-5/6"})

        w = self.worker
        token = w.root / "fake-token"
        token.write_text("test-only")
        sleep = self.mock_downloads(serve)
        with patch.dict(os.environ, AGPM_UPDATE_TOKEN_FILE=str(token)):
            self.assertEqual(w.fetch("assets/1", 6, True, digest=hashlib.sha256(b"abcdef").hexdigest()), b"abcdef")
        sleep.assert_called_once_with(2)
        self.assertEqual(seen, [None, None, "bytes=3-", "bytes=3-"])
        self.assertEqual(w.state["progress"], dict(stage="正在续传安装包", downloaded=6, total=6))
        self.assertFalse(list(w.root.glob("*.part")))
        self.assertNotIn("secret", w.path.read_text())

    def test_retry_budget_and_next_job(self):
        w = self.worker
        digest = hashlib.sha256(b"abcdef").hexdigest()
        seen = []
        def serve(request):
            seen.append(request.headers.get("Range"))
            if len(seen) == 1:
                return httpx.Response(200, content=b"abc", headers={"Content-Length":"6"})
            if len(seen) <= 5:
                return httpx.Response(503)
            return httpx.Response(206, content=b"def", headers={"Content-Range":"bytes 3-5/6"})

        sleep = self.mock_downloads(serve)
        with self.assertRaises(httpx.HTTPStatusError):
            w.fetch("assets/1", 6, True, digest=digest)
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [2, 4, 8, 16])
        w.cleanup()
        self.assertEqual((w.root / f"wheel-{digest}.part").read_bytes(), b"abc")
        self.assertEqual(w.fetch("assets/2", 6, True, digest=digest), b"abcdef")
        self.assertEqual(seen, [None] + ["bytes=3-"] * 5)

    def test_restart_reuses_verified_complete_cache(self):
        w = self.worker
        digest = hashlib.sha256(b"abcdef").hexdigest()
        path = w.root / f"wheel-{digest}.part"
        path.write_bytes(b"abcdef")
        with patch("deploy.supervisor.httpx.Client") as client:
            self.assertEqual(w.fetch("asset", 6, True, digest=digest), b"abcdef")
            client.assert_not_called()
        self.assertFalse(path.exists())

    def test_metadata_retries_from_zero_and_shows_reason(self):
        w = self.worker
        replies = [httpx.Response(200, content=b"ab", headers={"Content-Length":"6"}),
                   httpx.Response(502), httpx.Response(200, content=b"ok")]
        def serve(request):
            self.assertNotIn("Range", request.headers)
            return replies.pop(0)
        sleep = self.mock_downloads(serve)
        stages = []
        sleep.side_effect = lambda _: stages.append(w.state["progress"]["stage"])
        self.assertEqual(w.fetch("latest", 6), b"ok")
        self.assertIn("连接中断", stages[0])
        self.assertIn("HTTP 502", stages[1])
        self.assertIn("2/4", stages[1])
        self.assertEqual(w.state["progress"]["stage"], "正在检查版本和签名")
        replies.extend(httpx.Response(502) for _ in range(5))
        with self.assertRaises(httpx.HTTPStatusError):
            w.fetch("latest", 6)
        self.assertEqual(w.state["progress"]["stage"], "正在检查版本和签名")
        self.assertFalse(list(w.root.glob("*.part")))

    def test_invalid_ranges_ignored_ranges_and_corrupt_prefix(self):
        w = self.worker
        digest = hashlib.sha256(b"abcdef").hexdigest()
        path = w.root / f"wheel-{digest}.part"
        responses = []
        seen = []
        def serve(request):
            seen.append(request.headers.get("Range"))
            return responses.pop(0)
        self.mock_downloads(serve)
        for reply in [httpx.Response(416),
                      httpx.Response(206, content=b"def", headers={"Content-Range":"bytes 1-3/4"}),
                      httpx.Response(206, content=b"def", headers={"Content-Range":"bytes 3-5/6"}),
                      httpx.Response(200, content=b"abcdef")]:
            path.write_bytes(b"bad")
            seen.clear()
            responses[:] = [reply, httpx.Response(200, content=b"abcdef")]
            self.assertEqual(w.fetch("asset", 6, True, digest=digest), b"abcdef")
            self.assertEqual(seen, ["bytes=3-"] if reply.status_code == 200 else ["bytes=3-", None])
            self.assertFalse(path.exists())

    def test_download_isolation_limits_and_nonretryable_response(self):
        w = self.worker
        old = w.root / ("wheel-" + "a"*64 + ".part")
        old.write_bytes(b"old")
        digest = "b"*64
        path = w.root / f"wheel-{digest}.part"
        replies = [httpx.Response(403), httpx.Response(200, content=b"too big")]
        def serve(request):
            self.assertNotIn("Range", request.headers)
            return replies.pop(0)
        sleep = self.mock_downloads(serve)
        with self.assertRaises(httpx.HTTPStatusError):
            w.fetch("asset", 6, True, digest=digest)
        self.assertFalse(old.exists())
        with self.assertRaisesRegex(ValueError, "exceeds limit"):
            w.fetch("asset", 6, True, digest=digest)
        self.assertFalse(path.exists())
        path.symlink_to(w.path)
        with self.assertRaises(OSError):
            w.fetch("asset", 6, True, digest=digest)
        self.assertTrue(json.loads(w.path.read_bytes())["current"])
        sleep.assert_not_called()

    def test_download_progress_and_safe_failure(self):
        w = self.worker
        w.state.update(busy=True)
        def chunks():
            yield b"abc"
            self.assertEqual(updates.status(__version__)["progress"],
                             dict(stage="正在下载安装包", downloaded=3, total=6))
            yield b"def"
        with patch("deploy.supervisor.httpx.Client") as client:
            result = client.return_value.__enter__.return_value.stream.return_value.__enter__.return_value
            result.is_redirect = False
            result.status_code = 200
            result.headers = {"content-length": "6"}
            result.iter_bytes.return_value = chunks()
            with self.assertRaisesRegex(ValueError, "digest mismatch") as failed:
                w.prepare(self.new, "asset")
        self.assertIn("SHA-256", failure_reason(failed.exception))
        self.assertEqual(updates.status(__version__)["progress"]["stage"], "正在校验安装包")
        self.assertNotIn("secret", failure_reason(ValueError("https://example.test/?token=secret")))

    def test_install_failure_publishes_safe_stage_and_clears_progress(self):
        w = self.worker
        info = dict(self.new, sha256=hashlib.sha256(b"wheel").hexdigest())
        w.state.update(latest=info)
        save(w.path, w.state)
        self.assertTrue(updates.enqueue(updates.status(__version__), "install", updates.identity(info), "admin"))
        w.child = Mock()
        w.child.poll.return_value = None
        failed = subprocess.CompletedProcess(["pip"], 1, stderr=b"ProxyError: secret")
        with patch.object(w, "start"), patch.object(w, "latest", return_value=(info, "asset")), \
                patch.object(w, "fetch", return_value=b"wheel"), patch("sys.stderr", new_callable=io.StringIO), \
                patch("subprocess.run", side_effect=[subprocess.CompletedProcess([], 0), failed]), \
                patch("time.sleep", side_effect=lambda _: w.shutdown(None, None)):
            w.serve()
        status = updates.status(__version__)
        self.assertFalse(status["busy"])
        self.assertIsNone(status["progress"])
        self.assertEqual(status["error"], "安装服务和依赖失败 · 代理连接失败")
        self.assertEqual(status["history"][0]["message"], status["error"])
        self.assertNotIn("secret", w.path.read_text())

    def test_direct_tls_listener_and_health(self):
        w = self.worker
        self.assertEqual((w.host, w.tls_args), ("127.0.0.1", []))
        cert = w.root / "market.crt"
        key = w.root / "market.key"
        self.assertIn("中断", failure_reason(InterruptedError()))
        cert.touch()
        key.touch()
        with patch.dict(os.environ, AGPM_UPDATE_TLS_IP="192.0.2.1", AGPM_UPDATE_TLS_CERT=str(cert),
                        AGPM_UPDATE_TLS_KEY=str(key), AGPM_ORIGIN="https://hub.test"), patch("ssl.create_default_context") as context:
            w.configure_listener()
            context.assert_called_once_with(cafile=str(cert))
            with patch("subprocess.Popen") as launch, patch("deploy.supervisor.httpx.Client") as client:
                w.start(dict(self.old, slot="test"))
                args = launch.call_args.args[0]
                self.assertIn("192.0.2.1", args)
                self.assertIn(str(key), args)
                self.assertNotIn("AGPM_UPDATE_TLS_KEY", launch.call_args.kwargs["env"])
                w.child.poll.return_value = None
                get = client.return_value.__enter__.return_value.get
                get.return_value.status_code = 200
                get.return_value.json.return_value = dict(version=__version__, commit=self.old["commit"], ready=True)
                self.assertTrue(w.healthy(self.old))
                self.assertIs(client.call_args.kwargs["verify"], context.return_value)
                self.assertEqual(context.call_count, 2)
                get.assert_called_once_with(f"https://192.0.2.1:{w.port}/api/health",
                                            extensions={"sni_hostname":"hub.test"})
            with patch.dict(os.environ, AGPM_UPDATE_TLS_KEY=""), self.assertRaises(ValueError):
                w.configure_listener()
            os.environ["AGPM_UPDATE_TLS_IP"] = "0.0.0.0"
            with self.assertRaises(ValueError):
                w.configure_listener()

    def test_runner_reinstall_preserves_active_on_pip_failure(self):
        root = self.worker.data / "install"
        root.mkdir()
        script = (Path(__file__).resolve().parents[1] / "deploy/install.sh").read_text()
        # Run only the runner setup, with a fake venv and pip, never system commands as root.
        runner = script.split("cd /opt/agent-hub\n", 1)[1].split("\n)\n", 1)[0]
        python = root / "python"
        python.write_text("""#!/bin/sh
if [ "$1" = -m ]; then
  mkdir -p "$4/bin"
  printf '#!/bin/sh\\nexit "${FAIL:-0}"\\n' > "$4/bin/python"
  chmod +x "$4/bin/python"
else
  exec python3 "$@"
fi
""")
        python.chmod(0o755)
        active = root / "runner-current"
        mask = next(line for line in script.splitlines() if line.startswith("umask "))
        for fail, expected in [(0, "runner-a"), (1, "runner-a"), (0, "runner-b"), (0, "runner-a")]:
            result = subprocess.run(["sh", "-ec", "umask 077\n" + mask + "\n" + runner],
                                    cwd=root, env=dict(os.environ, python=str(python), FAIL=str(fail)))
            self.assertEqual(result.returncode, fail)
            self.assertEqual(active.readlink(), Path(expected))
            self.assertTrue((active / "bin/python").stat().st_mode & 0o004)

    def test_signature_scope_and_same_version(self):
        w = self.worker
        raw = json.dumps(self.new).encode()
        envelope = dict(payload=base64.b64encode(raw).decode(),
                        signature=base64.b64encode(self.key.sign(raw)).decode())
        self.assertEqual(verify(json.dumps(envelope), w.key, w.repo), self.new)
        with self.assertRaises(ValueError):
            verify(json.dumps(envelope), w.key, "different/repo")
        envelope["payload"] = base64.b64encode(raw+b" ").decode()
        with self.assertRaises(InvalidSignature):
            verify(json.dumps(envelope), w.key, w.repo)
        self.assertTrue(newer(self.new, self.old))
        self.assertFalse(newer(self.old, self.new))
        self.assertFalse(newer(dict(self.new, version="0.1.0"), self.old))
        with patch.object(w, "fetch", return_value=b"invalid"), patch("subprocess.run") as run:
            with self.assertRaisesRegex(ValueError, "digest"):
                w.prepare(self.new, "assets/42")
            run.assert_not_called()

    def test_admin_only_and_duplicate_request(self):
        w = self.worker
        spec = importlib.util.find_spec("agpm.server")
        server = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(server)
        path = "/api/admin/updates"
        request = dict(action="install", target=updates.identity(self.new))
        with TestClient(server.app, base_url=server.ORIGIN, headers={"Origin":server.ORIGIN}) as client:
            client.post("/api/login", json=dict(username="member", password="test-b")).raise_for_status()
            self.assertEqual(client.get(path).status_code, 403)
            self.assertEqual(client.post(path, json=request).status_code, 403)
            client.post("/api/login", json=dict(username="admin", password="test-a")).raise_for_status()
            self.assertTrue(client.get(path).json()["enabled"])
            self.assertEqual(client.post(path, json=dict(action="install", target="old")).status_code, 409)
            self.assertEqual(client.post(path, json=request).status_code, 200)
            self.assertEqual(client.post(path, json=request).status_code, 409)
            self.assertTrue(client.get(path).json()["busy"])
            job = json.loads(w.request.read_text())
            self.assertEqual(job["actor"], "admin")
            with patch.object(w, "latest", return_value=(dict(self.new, build=3), "assets/42")), \
                    patch.object(w, "prepare") as prepare:
                with self.assertRaisesRegex(ValueError, "Stale"):
                    w.handle(job)
                prepare.assert_not_called()
            w.guard.touch()
            self.assertEqual(client.post("/api/logout").status_code, 503)
            self.assertEqual(client.get("/api/health").json()["version"], __version__)
            w.guard.unlink()
            with patch.dict(os.environ, AGPM_UPDATE_DIR=""):
                self.assertFalse(updates.status(__version__)["enabled"])
                with patch.object(server, "native_clients", {}), patch.object(server, "client_package", return_value=b"tgz"):
                    self.assertTrue(client.get("/api/health").json()["ready"])
                    with patch.dict(os.environ, AGPM_REQUIRE_NATIVE_CLIENTS="1"):
                        self.assertFalse(client.get("/api/health").json()["ready"])

    def db(self, sql):
        with closing(sqlite3.connect(self.worker.db)) as db, db:
            return db.execute(sql).fetchall()

    def test_changed_commit_with_identical_package(self):
        state = updates.status(__version__)
        state["latest"] = dict(self.new, build=3, commit="c"*40)
        self.assertFalse(updates.enqueue(state, "install", updates.identity(self.new), "admin"))
        self.assertFalse(self.worker.request.exists())

    def test_cannot_rollback_access_schema_to_team_only_server(self):
        w = self.worker
        old = dict(self.old, version="0.2.10")
        w.state["previous"] = old
        save(w.path,w.state)
        self.db("CREATE TABLE plugin_access (scope TEXT)")
        self.assertIsNone(updates.status(__version__)["previous"])
        with patch("deploy.supervisor.subprocess.Popen") as launch:
            with self.assertRaises(RuntimeError):
                w.start(old)
            launch.assert_not_called()

    def test_disk_failure_keeps_original(self):
        w = self.worker
        self.db("CREATE TABLE items (id)")
        def partial(source, destination):
            destination.write_bytes(b"partial")
            raise OSError("disk full")

        with patch("deploy.supervisor.snapshot", partial), patch.object(w, "start") as start:
            with self.assertRaises(OSError):
                w.switch(self.new)
            start.assert_called_with(self.old)
        self.assertEqual(list(w.root.glob("backup-*")), [])
        self.assertFalse(w.guard.exists())

    def test_switch_rollback_preserves_new_data(self):
        w = self.worker
        self.db("CREATE TABLE items (id)")
        with patch.object(w, "start"), patch.object(w, "healthy", return_value=True):
            w.switch(self.new)
            self.assertFalse(w.state["available"])
            self.db("INSERT INTO items VALUES (42)")
            w.handle(dict(action="rollback", release=self.old))
            self.assertEqual(w.state["current"], self.old)
            self.assertTrue(w.state["available"])
        self.assertEqual(self.db("SELECT * FROM items"), [(42,)])
        self.assertFalse(w.guard.exists())

    def test_failed_health_and_interrupted_trial(self):
        w = self.worker
        self.db("CREATE TABLE items (id)")
        self.db("INSERT INTO items VALUES (42)")

        def fail(target):
            self.assertTrue(w.guard.exists())
            self.db("DROP TABLE items")
            return False

        with patch.object(w, "start") as start, patch.object(w, "healthy", fail):
            with self.assertRaises(RuntimeError):
                w.switch(self.new)
            start.assert_called_with(self.old)
        self.assertEqual(self.db("SELECT * FROM items"), [(42,)])
        snapshot(w.db, w.root / "snapshot")
        w.guard.touch()
        w.state["backup"] = "snapshot"
        save(w.path, w.state)
        self.db("DROP TABLE items")
        w.recover()
        w.recover()
        self.assertEqual(self.db("SELECT * FROM items"), [(42,)])
        self.assertFalse(w.guard.exists())

    def test_restore_over_corrupt_trial(self):
        w = self.worker
        self.db("CREATE TABLE items (id)")
        self.db("INSERT INTO items VALUES (42)")
        w.state["backup"] = w.backup()
        w.guard.touch()
        for suffix in ("", "-wal", "-shm", "-journal"):
            Path(str(w.db) + suffix).write_bytes(b"bad header" * 1000)
        w.recover()
        self.assertEqual(self.db("SELECT * FROM items"), [(42,)])
        self.assertFalse(w.guard.exists())

    def test_missing_latest_and_pruning(self):
        w = self.worker
        self.db("CREATE TABLE items (id)")
        del w.state["latest"]
        w.state.update(previous=self.new)
        with patch.object(w, "start"), patch.object(w, "healthy", return_value=True):
            w.handle(dict(action="rollback", release=self.new))
            self.assertFalse(w.state["available"])
        for _ in range(4):
            w.backup()
        w.cleanup()
        self.assertEqual(len(list(w.root.glob("backup-*.sqlite3"))), 3)

    def test_restore_space_checked(self):
        w = self.worker
        self.db("CREATE TABLE items (id)")
        with patch("shutil.disk_usage", side_effect=[type("Disk", (), {"free": 2**40}),
                                                    type("Disk", (), {"free": 0})]):
            with self.assertRaises(OSError):
                w.check_space()

    def test_changed_release_can_be_confirmed_again(self):
        w = self.worker
        newer_release = dict(self.new, build=3)
        self.assertTrue(updates.enqueue(updates.status(__version__), "install", updates.identity(self.new), "admin"))
        w.child = Mock()
        w.child.poll.return_value = None
        with patch("signal.signal"), patch.object(w, "start"), patch.object(w, "stop") as stop, \
                patch.object(w, "latest", return_value=(newer_release, "asset")), \
                patch("time.sleep", side_effect=lambda _: w.shutdown(None, None)):
            w.run()
            stop.assert_called_once()
        status = updates.status(__version__)
        self.assertFalse(status["error"])
        self.assertTrue(updates.enqueue(status, "install", updates.identity(newer_release), "admin"))

    def test_dependency_network_and_safe_logs(self):
        w = self.worker
        info = dict(self.new, sha256=hashlib.sha256(b"wheel").hexdigest())
        mirror = "https://example.test/simple"
        failed = subprocess.CompletedProcess(["pip"], 1, stderr=b"ProxyError: secret")
        with patch.dict(os.environ, PIP_INDEX_URL=mirror, AGPM_UPDATE_TOKEN_FILE="secret"), \
                patch.object(w, "fetch", return_value=b"wheel"), patch("sys.stderr", new_callable=io.StringIO) as log, \
                patch("subprocess.run", side_effect=[subprocess.CompletedProcess([], 0), failed]) as run:
            with self.assertRaises(subprocess.CalledProcessError):
                w.prepare(info, "asset")
            self.assertEqual(failure_reason(subprocess.CalledProcessError(1, "pip", stderr=failed.stderr)), "代理连接失败")
            self.assertIn("ProxyError", log.getvalue())
            self.assertNotIn("secret", log.getvalue())
            self.assertEqual(run.call_args.kwargs["env"]["PIP_INDEX_URL"], mirror)
            self.assertNotIn("AGPM_UPDATE_TOKEN_FILE", run.call_args.kwargs["env"])
