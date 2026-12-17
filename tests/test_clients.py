import base64
import importlib.util
import io
import json
import os
from pathlib import Path
import shlex
import tempfile
import unittest
import zipfile
from unittest.mock import patch, Mock
from contextlib import nullcontext

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi.testclient import TestClient

from agpm import __version__, cli
from agpm.native import filename, read_client
from agpm.package import canonical, digest, inspect_bundle


HEADERS = {
    "linux-amd64": b"\x7fELF\x02\x01" + bytes(12) + b"\x3e\0",
    "windows-amd64": b"MZ" + bytes(58) + (64).to_bytes(4, "little") + b"PE\0\0\x64\x86",
    "darwin-arm64": bytes.fromhex("cffaedfe0c000001"),
}


def stage(root, target, data, version=__version__):
    path = root / filename(version, target)
    path.write_bytes(data)
    path.with_name(path.name + ".sha256").write_text(digest(data))
    return path


class LoginTests(unittest.TestCase):
    def test_callback_timeout_restarts_manual_without_reusing_grant(self):
        grant = dict(user_code="11111111", device_code="one", interval=3, loopback=True)
        other = dict(grant, device_code="two", user_code="22222222")
        listener = Mock(proof=None)
        replies = [grant, {"status": "callback_required"}, other, {"status": "denied"}]
        with patch.object(cli, "api", side_effect=replies) as api, patch.object(
                cli, "login_browser", side_effect=[nullcontext(listener), nullcontext(None)]) as browser, \
                patch.object(cli.time, "sleep"), patch.object(cli.time, "monotonic",
                    side_effect=[0, 1, 2, 6, 7, 8]):
            with self.assertRaisesRegex(cli.ClientError, "拒绝"):
                cli.login(publish=True)
        self.assertTrue(api.call_args_list[1].args[1]["report_callback"])
        self.assertEqual(browser.call_args.args[:2], ("22222222", False))
        self.assertEqual(api.call_args.args[1], {"device_code": "two"})

    def test_premature_proof_respects_interval(self):
        listener = Mock(proof="a"*43)
        grant = dict(user_code="11111111", device_code="one", interval=3, loopback=True)
        with patch.object(cli, "api", side_effect=[grant, {"status": "pending"}, {"status": "denied"}]), \
                patch.object(cli, "login_browser", return_value=nullcontext(listener)), \
                patch.object(cli.time, "sleep") as sleep, patch.object(cli.time, "monotonic",
                    side_effect=[0, 1, 2, 3, 4, 8]):
            with self.assertRaisesRegex(cli.ClientError, "拒绝"):
                cli.login()
        sleep.assert_called_once_with(3)
        self.assertIsNone(listener.proof)

    def test_loopback_ignores_proxy(self):
        with patch.object(cli, "SERVER", "http://127.0.0.1:8000"), patch.object(cli, "build_opener") as build:
            build.return_value.open.return_value.__enter__.return_value.read.return_value = b"{}"
            cli.api("/health", authenticated=False)
            self.assertEqual(build.call_args.args[0].proxies, {})


class AgentEntry(unittest.TestCase):
    def test_public_upload_instructions(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
                "AGPM_DATA": tmp, "AGPM_ORIGIN": "https://hub.test", "AGPM_CLIENT_DIR": tmp,
                "AGPM_CLIENT_TARBALL": tmp + "/missing", "AGPM_DEV_USERS": "{}"}):
            spec = importlib.util.find_spec("agpm.server")
            server = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(server)
            with TestClient(server.app, base_url=server.ORIGIN) as public:
                for path in ("/", "/index.html"):
                    response = public.get(path)
                    self.assertEqual(response.status_code, 200)
                    body = response.text.split("<body>", 1)[1]
                    self.assertIn("agpm --version", body)
                    self.assertIn('href="/llms.txt"', body)
                    self.assertIn('href="/api/client"', body)
                    self.assertIn("agpm push", body)
                guide = public.get("/llms.txt")
                self.assertEqual(guide.status_code, 200)
                self.assertTrue(guide.headers["content-type"].startswith("text/plain"))
                self.assertEqual(guide.headers["cache-control"], "no-cache")
                self.assertEqual(public.get("/api/me").status_code, 401)
                self.assertFalse(public.cookies)

        text = guide.text
        self.assertLess(text.index("agpm --version"), text.index("/api/client"))
        self.assertLess(text.index("用户终端"), text.index("agpm market add"))
        self.assertIn("绝对路径", text)
        for term in ("/api/client/download/", "SHA-256", "agpm whoami --market", "--publish", "--access"):
            self.assertIn(term, text)
        parser = cli.build_parser()
        commands = [parser.parse_args(shlex.split(line)[1:]) for line in text.splitlines()
                    if line.startswith("agpm ")]
        push = next(args for args in commands if args.action == "push")
        self.assertTrue(push.market and push.access)
        manifest = json.loads(next(line for line in text.splitlines() if line.startswith("{")))
        self.assertEqual(push.plugin.split("/")[1], manifest["name"])
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as bundle:
            bundle.writestr("SKILL.md", f"---\nname: {manifest['name']}\ndescription: 示例\n---\n")
        inspect_bundle(data.getvalue(), manifest)


class NativeClients(unittest.TestCase):
    def test_download_signed_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
                "AGPM_DATA": tmp, "AGPM_CLIENT_DIR": tmp, "AGPM_DEV_USERS": '{"admin":"test-only"}',
                "AGPM_ORIGIN": "http://127.0.0.1:8000", "AGPM_CLIENT_TARBALL": tmp + "/missing"}):
            paths = {k: stage(Path(tmp), k, data) for k, data in HEADERS.items()}
            spec = importlib.util.find_spec("agpm.server")
            server = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(server)
            with TestClient(server.app, base_url=server.ORIGIN) as public:
                key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(public.get("/api/signing-key").json()["ed25519"]))
                info = public.get("/api/client").json()
                self.assertFalse(info["available"])  # legacy npm flag
                self.assertEqual(info["platforms"].keys(), HEADERS.keys())
                npm = Path(tmp) / "client.tgz"
                npm.write_bytes(b"test-npm")
                with patch.dict(os.environ, AGPM_CLIENT_TARBALL=str(npm)):
                    item = public.get("/api/client").json()["npm"]
                    key.verify(base64.b64decode(item["signature"]), canonical(item["descriptor"]))
                    npm.write_bytes(b"changed")
                    data = public.get("/api/client/download").content
                    self.assertEqual(data, b"test-npm")
                    self.assertEqual(item["descriptor"]["sha256"], digest(data))
                for target, item in info["platforms"].items():
                    paths[target].write_bytes(b"changed")
                    response = public.get("/api/client/download/" + target)
                    meta = item["descriptor"]
                    key.verify(base64.b64decode(item["signature"]), canonical(meta))
                    self.assertEqual(response.content, HEADERS[target])
                    self.assertEqual(meta["sha256"], digest(response.content))
                    self.assertEqual(meta["size"], len(response.content))
                    self.assertEqual(meta["target"], target)
                    self.assertEqual(meta["version"], __version__)
                    self.assertIn(paths[target].name, response.headers["content-disposition"])
                self.assertEqual(public.get("/api/client/download/darwin-amd64").status_code, 404)
                with self.assertLogs("agpm.server", level="WARNING"):
                    self.assertEqual(server.load_clients(), {})

    def test_wrong_arch_version_missing_hash_and_link(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, target = Path(tmp), "linux-amd64"
            stage(root, target, HEADERS[target], "0.0.0")
            with self.assertRaises(FileNotFoundError):
                read_client(root, __version__, target)
            stage(root, target, HEADERS["darwin-arm64"])
            with self.assertRaises(ValueError):
                read_client(root, __version__, target)
            path = stage(root, target, HEADERS[target])
            checksum = path.with_name(path.name + ".sha256")
            checksum.unlink()
            with self.assertRaises(FileNotFoundError):
                read_client(root, __version__, target)
            checksum.symlink_to(path)
            with self.assertRaises(ValueError):
                read_client(root, __version__, target)

    def test_windows_paths_and_frozen_launcher(self):
        for name in ("C:relative", "/outside", "CON", "bin/NUL.txt", "file.", ".. /test"):
            with self.assertRaises(cli.ClientError):
                cli.validate_windows_path(name)
        cli.validate_windows_path("bin/工具.exe")
        meta = {"name": "tool", "type": "mcp", "version": "1.0.0",
                "mcp": {"executables": {"windows-amd64": "bin/tool.exe"}}}
        with patch.object(cli.sys, "frozen", True, create=True), patch.object(cli.platform, "system", return_value="Windows"), \
                patch.object(cli.platform, "machine", return_value="AMD64"), patch.dict(os.environ, {"AGPM_NPM_LAUNCHER": "stale"}):
            entry = cli.target_entry(None, meta, "codex", Path("config"), "binding", "bundle")
            self.assertEqual(entry["config"], {"command": cli.sys.executable, "args": ["run", "binding"]})
            self.assertEqual(entry["entrypoint"], "bin/tool.exe")
