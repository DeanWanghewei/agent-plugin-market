"""Resource publication and sharing in an isolated market."""
import importlib.util
import io
import json
import tarfile
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from agpm import cli
from agpm.imports import candidates
from agpm.package import DOCUMENTS, archive, digest, document_bundle, inspect_bundle


def metadata(kind, **extra):
    return dict(schemaVersion=1, type=kind, name="demo-" + kind, version="1.0.0",
                title="示例", description="资源测试", **extra)


class Resources(unittest.TestCase):
    def test_document_validation(self):
        for version in ("01.2.3", "1.2", "1.2." + "1" * 45):
            meta = dict(metadata("role"), version=version)
            with self.assertRaisesRegex(ValueError, "版本号.*前导零.*48"):
                inspect_bundle(document_bundle(meta, "角色"), meta)
        for text in ("  ", "\x00", "中" * 90000):
            with self.assertRaises(ValueError):
                inspect_bundle(document_bundle(metadata("role"), text), metadata("role"))
        for refs in (["demo-team@1.0.0"], ["role@latest"], ["demo@1.0.0", "demo@2.0.0"], [None]):
            meta = metadata("team", references=refs)
            with self.assertRaises(ValueError):
                inspect_bundle(document_bundle(meta, "团队"), meta)

    def test_install_stops_before_selecting_targets(self):
        args = SimpleNamespace(plugin="data/demo-prompt@1.0.0", tenant="data")
        with patch.object(cli, "resolve", return_value={"manifest": metadata("prompt")}), \
                patch.object(cli, "select_targets") as targets, self.assertRaisesRegex(cli.ClientError, "导出"):
            cli.install(args)
        targets.assert_not_called()

    def test_document_flow(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
                "AGPM_DATA": tmp, "AGPM_DEV_USERS": '{"admin":"local-a","writer":"local-b","reader":"local-c"}',
                "AGPM_SUPER_ADMINS": "admin", "AGPM_ORIGIN": "http://127.0.0.1:8000", "AGPM_SSO_HOST": ""}):
            spec = importlib.util.find_spec("agpm.server")
            server = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(server)

            with TestClient(server.app, base_url=server.ORIGIN) as public:
                with patch.dict(os.environ, {"AGPM_PIP_INDEX_URL": "https://mirror.example/simple/"}):
                    info = public.get("/api/client").json()
                    self.assertEqual(info["pipIndex"], "https://mirror.example/simple/")
                    self.assertTrue(info["available"])
                package = public.get("/api/client/download")
                self.assertIn(server.CLIENT_NAME, package.headers["content-disposition"])
                with tarfile.open(fileobj=io.BytesIO(package.content)) as tar:
                    self.assertEqual(json.load(tar.extractfile("package/package.json"))["version"], info["version"])
                    self.assertTrue(tar.getmember("package/bin/agpm.cjs").mode & 0o100)
                    self.assertIn("package/agpm/cli.py", tar.getnames())
                with patch.dict(os.environ, {"AGPM_CLIENT_TARBALL": tmp + "/missing.tgz",
                                             "AGPM_PIP_INDEX_URL": "https://user:secret@example.org"}):
                    info = public.get("/api/client").json()
                    self.assertFalse(info["available"])
                    self.assertNotIn("pipIndex", info)
                    self.assertEqual(public.get("/api/client/download").status_code, 404)

            def login(name, password):
                client = TestClient(server.app, base_url=server.ORIGIN, headers={"Origin": server.ORIGIN})
                result = client.post("/api/login", json={"username": name, "password": password})
                self.assertEqual(result.status_code, 200, result.text)
                return client

            admin, writer, reader = login("admin", "local-a"), login("writer", "local-b"), login("reader", "local-c")
            root = "/api/t/data"
            admin.post("/api/admin/tenants", json={"id": "data", "label": "Data", "admin": "admin"}).raise_for_status()
            admin.put(root + "/members", json={"username": "writer", "role": "publisher"}).raise_for_status()
            for kind, filename in DOCUMENTS.items():
                meta = metadata(kind)
                text = "示例 {{输入}}\n<script>原样显示</script>"
                data = {"manifest": json.dumps(meta), "publish_now": "true", "document": text}
                result = admin.post(root + "/releases", data=data)
                self.assertEqual(result.status_code, 200, result.text)
                path = root + "/releases/" + meta["name"] + "/1.0.0"
                self.assertEqual(reader.get(path + "/document").status_code, 404)
                self.assertEqual(admin.get(path + "/document").json(), {"text": text})
                items = admin.get(root + "/plugins", params={"kind": kind, "q": "示例"}).json()
                self.assertEqual([item["manifest"] for item in items], [meta])
                blob = admin.get(path + "/artifact").content
                self.assertEqual(digest(blob), items[0]["sha256"])
                files = archive(blob)
                self.assertEqual(files[filename].decode(), text)
                self.assertEqual(candidates(files)[0]["manifest"], meta)

            admin.put(root + "/members", json={"username": "reader", "role": "member"}).raise_for_status()
            meta = dict(metadata("agent"), name="combined", references=["demo-role@1.0.0"])
            data = {"manifest": json.dumps(meta), "document": "助手"}
            self.assertEqual(reader.post(root + "/releases", data=data).status_code, 403)
            # Old open tabs promised review. A missing confirmation must not sign a release.
            response = writer.post(root + "/releases", data=data)
            self.assertEqual(response.status_code, 409)
            data["publish_now"] = "true"
            writer.post(root + "/releases", data=data).raise_for_status()
            path = root + "/releases/combined/1.0.0"
            self.assertEqual(reader.get(path + "/document").json()["text"], "助手")
            self.assertTrue(writer.get(path).json()["signature"])
            self.assertEqual(admin.get(path + "/document?review=true").json()["text"], "助手")
            rows = admin.get(root + "/reviews").json()
            hashes = {r["descriptor"]["manifest"]["name"]: r["descriptor"]["sha256"] for r in rows}
            admin.post(root + "/releases/demo-role/1.0.0/review", json={
                "decision": "withdraw", "note": "更新", "sha256": hashes["demo-role"]}).raise_for_status()
            self.assertEqual(reader.get(root + "/releases/demo-role/1.0.0/document").status_code, 404)
            decision = {"decision": "publish", "note": "检查引用", "sha256": hashes["combined"]}
            self.assertEqual(admin.post(path + "/review", json=decision).status_code, 403)
            stale = dict(meta, version="1.0.1")
            self.assertEqual(writer.post(root + "/releases", data=dict(manifest=json.dumps(stale), document="助手")).status_code, 409)
            meta.update(version="1.0.1", references=["demo-rule@1.0.0"])
            blob = document_bundle(meta, "助手")
            token = writer.post(root + "/preview", files={"bundle": ("agent.zip", blob)}).json()["token"]
            writer.post(root + "/releases", data={"manifest": json.dumps(meta), "preview_token": token, "publish_now": "true", "release_notes": "更新引用"}).raise_for_status()
            path = root + "/releases/combined/1.0.1"
            self.assertTrue(writer.get(path).json()["owned"])
            self.assertFalse(reader.get(path).json()["owned"])
            result = reader.get(path + "/document").json()
            self.assertEqual(result["text"], "助手")
            self.assertEqual(result["references"], [dict(ref="demo-rule@1.0.0", type="rule", status="published")])
            self.assertEqual(writer.get(root + "/releases/combined/1.0.0/document?review=true").json()["suggestion"], "1.0.2")
            admin.post(root + "/releases/demo-rule/1.0.0/review", json={
                "decision": "revoke", "note": "更新", "sha256": hashes["demo-rule"]}).raise_for_status()
            self.assertEqual(reader.get(path + "/document").json()["references"][0]["status"], "revoked")
            self.assertEqual(reader.get(path).json()["references"][0]["status"], "revoked")
