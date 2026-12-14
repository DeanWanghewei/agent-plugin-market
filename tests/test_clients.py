import base64
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi.testclient import TestClient

from agpm import __version__, cli
from agpm.native import filename, read_client
from agpm.package import canonical, digest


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
