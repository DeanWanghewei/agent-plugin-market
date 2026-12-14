"""Shared publication against a temporary SQLite market and isolated sessions."""
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import zipfile

from fastapi.testclient import TestClient

from agpm import cli
from agpm.package import archive, digest


class Maintainers(unittest.TestCase):
    root = "/api/t/team"
    path = root + "/plugins/demo/maintainers"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        accounts = {name: "local-" + name for name in ("owner", "dev", "peer", "admin", "other")}
        with patch.dict(os.environ, AGPM_DATA=tmp.name, AGPM_DEV_USERS=json.dumps(accounts),
                        AGPM_SUPER_ADMINS="admin", AGPM_ORIGIN="http://127.0.0.1:8000", AGPM_SSO_HOST=""):
            spec = importlib.util.find_spec("agpm.server")
            self.server = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.server)
        for name, password in accounts.items():
            client = TestClient(self.server.app, base_url=self.server.ORIGIN, headers={"Origin": self.server.ORIGIN})
            self.addCleanup(client.close)
            client.post("/api/login", json=dict(username=name, password=password)).raise_for_status()
            setattr(self, name, client)
        self.admin.post("/api/admin/tenants", json=dict(id="team", label="Team", admin="admin")).raise_for_status()
        for name, role in (("owner", "publisher"), ("dev", "member"), ("peer", "publisher")):
            self.member(name, role)

    def member(self, name, role):
        self.admin.put(self.root + "/members", json=dict(username=name, role=role)).raise_for_status()

    def grant(self, user="dev", action="add"):
        return self.owner.put(self.path, json=dict(username=user, action=action))

    def submit(self, client, version, base=None, **extra):
        data = dict(manifest=json.dumps(dict(self.meta, version=version)), **extra)
        if base is not None:
            data["base_version"] = base
        files = {} if "preview_token" in data else {"bundle": ("demo.zip", self.bundle)}
        return client.post(self.root + "/releases", data=data, files=files)

    def review(self, version, decision="publish"):
        row = next(r for r in self.admin.get(self.root + "/reviews").json() if r["version"] == version)
        return self.admin.post(self.root + "/releases/demo/" + version + "/review",
                               json=dict(decision=decision, sha256=row["descriptor"]["sha256"], note="checked"))

    def create(self, kind="skill"):
        self.meta = dict(name="demo", type=kind, schemaVersion=1, title="Demo", description="Sample", version="1.0.0")
        blob = io.BytesIO()
        with zipfile.ZipFile(blob, "w") as archive:
            if kind == "skill":
                archive.writestr("SKILL.md", "---\nname: demo\ndescription: Sample\n---\nDemo")
            else:
                self.meta["mcp"] = dict(transport="stdio", executables={"linux-amd64": "bin/demo"})
                archive.writestr("plugin.json", json.dumps(self.meta))
                archive.writestr("bin/demo", b"test")
        self.bundle = blob.getvalue()
        self.submit(self.owner, "1.0.0").raise_for_status()
        self.review("1.0.0").raise_for_status()
        self.assertEqual(self.grant().json(), ["dev"])

    def test_owner_controls_and_tenant_boundary(self):
        self.create()
        self.assertEqual(self.grant().json(), ["dev"])
        for client in (self.dev, self.admin, self.peer):
            self.assertEqual(client.get(self.path).status_code, 403)
            self.assertEqual(client.put(self.path, json=dict(username="peer", action="add")).status_code, 403)
        self.assertEqual(self.grant("owner").status_code, 422)
        self.assertEqual(self.grant("other").status_code, 422)
        self.assertEqual(self.dev.post(self.root + "/preview", data={"source": "private"}).status_code, 403)
        self.assertEqual(self.submit(self.peer, "1.0.1", "1.0.0").status_code, 403)
        self.assertEqual(self.submit(self.dev, "1.0.1", "1.0.0", publish_now="true").status_code, 404)
        self.assertEqual(self.dev.post(self.root + "/releases", data={"manifest": '{"name":"new"}'}).status_code, 403)
        self.admin.post("/api/admin/tenants", json=dict(id="second", label="Team 2", admin="admin")).raise_for_status()
        self.admin.put("/api/t/second/members", json=dict(username="dev", role="member")).raise_for_status()
        data = dict(manifest=json.dumps(self.meta), base_version="none")
        self.admin.post("/api/t/second/releases", data=data, files={"bundle": ("demo.zip", self.bundle)}).raise_for_status()
        self.assertEqual(self.dev.post("/api/t/second/releases", data=data,
                                      files={"bundle": ("demo.zip", self.bundle)}).status_code, 403)
        self.assertEqual(self.dev.get("/api/t/second/reviews").json(), [])
        self.member("dev", "reviewer")
        self.assertEqual(self.grant().status_code, 422)
        self.member("dev", "member")
        self.assertEqual(self.owner.get(self.path).json(), [])
        self.grant().raise_for_status()
        self.member("dev", "remove")
        self.member("dev", "member")
        self.assertEqual(self.submit(self.dev, "1.0.1", "1.0.0").status_code, 403)
        self.assertEqual(self.grant("peer").json(), ["peer"])
        self.admin.put(self.root + "/plugins/demo/owner", json={"username": "peer"}).raise_for_status()
        self.assertEqual(self.peer.get(self.path).json(), [])
        self.assertEqual(self.grant().status_code, 403)
        self.assertEqual(self.submit(self.owner, "1.0.1", "1.0.0").status_code, 403)

    def test_scope_follows_validated_resource_type(self):
        # JSON decoding uses the last occurrence. The signed descriptor is canonical.
        manifest = ('{"type":"skill","type":"role","name":"demo","version":"1.0.0",'
                    '"schemaVersion":1,"title":"Demo","description":"Sample"}')
        self.owner.post(self.root + "/releases", data=dict(manifest=manifest, document="demo")).raise_for_status()
        self.review("1.0.0").raise_for_status()
        self.assertEqual(self.grant().status_code, 403)

    def test_owner_demoted_to_read_only(self):
        self.create()
        self.member("owner", "reviewer")
        self.assertEqual(self.grant("peer").status_code, 403)
        self.assertEqual(self.submit(self.owner, "1.0.1", "1.0.0").status_code, 403)
        preview = self.owner.post(self.root + "/preview", files={"bundle": ("demo.zip", self.bundle)})
        self.assertEqual(preview.status_code, 403)
        self.member("owner", "publisher")
        self.assertEqual(self.owner.get(self.path).json(), ["dev"])

    def test_legacy_pending_before_first_grant(self):
        self.create()
        self.grant(action="remove").raise_for_status()
        for version in ("1.1.0", "1.2.0"):
            self.submit(self.owner, version).raise_for_status()
        self.assertEqual(self.grant().status_code, 409)
        self.assertEqual(self.owner.get(self.path).json(), [])
        self.review("1.1.0").raise_for_status()
        self.assertEqual(self.grant().status_code, 409)
        self.review("1.2.0", "reject").raise_for_status()
        self.assertEqual(self.grant().json(), ["dev"])
        self.assertEqual(self.submit(self.dev, "1.3.0", "1.0.0").status_code, 409)

    def test_mcp_preview_review_and_revocation(self):
        self.create("mcp")
        self.grant("peer").raise_for_status()
        for path in ("/plugins", "/releases/demo/1.0.0"):
            result = self.dev.get(self.root + path).json()
            item = result[0] if isinstance(result, list) else result
            self.assertFalse(item["owned"])
            self.assertTrue(item["maintainer"])
        preview = self.dev.post(self.root + "/preview", files={"bundle": ("demo.zip", self.bundle)}).json()
        self.assertEqual(preview["choices"][0]["suggestion"], "1.0.1")
        token = preview["token"]
        self.assertEqual(self.submit(self.dev, "1.0.1", "none", preview_token=token).status_code, 409)
        self.assertEqual(self.submit(self.dev, "1.0.1", "1.0.0", preview_token=token).json()["status"], "pending")
        row = self.peer.get(self.root + "/reviews").json()[0]
        self.assertEqual((row["owner"], row["submitter"], row["base_version"]), ("owner", "dev", "1.0.0"))
        path = self.root + "/releases/demo/1.0.1"
        artifact = self.peer.get(path + "/review-artifact").content
        self.assertEqual(archive(artifact), archive(self.bundle))
        self.assertEqual(digest(artifact), row["descriptor"]["sha256"])
        self.assertEqual(self.peer.get(path + "/artifact").status_code, 404)
        self.assertEqual(self.peer.post(path + "/review", json=dict(decision="publish", note="ok")).status_code, 404)
        self.grant("peer", "remove").raise_for_status()
        self.assertEqual(self.peer.get(path + "/review-artifact").status_code, 404)
        self.review("1.0.0", "withdraw").raise_for_status()
        self.assertEqual(self.review("1.0.1").status_code, 409)
        self.review("1.0.1", "reject").raise_for_status()
        self.submit(self.dev, "1.0.2", "none").raise_for_status()
        self.review("1.0.2").raise_for_status()

    def test_concurrent_updates_and_stale_base(self):
        self.create()
        self.assertEqual(self.submit(self.owner, "1.0.1").status_code, 409)
        with ThreadPoolExecutor(2) as pool:
            futures = [pool.submit(self.submit, client, version, "1.0.0")
                       for client, version in [(self.owner, "1.1.0"), (self.dev, "1.2.0")]]
            results = [future.result() for future in futures]
        self.assertEqual(sorted(r.status_code for r in results), [200, 409])
        winner = next(r.json()["version"] for r in results if r.is_success)
        self.assertEqual(len(self.dev.get(self.root + "/reviews").json()), 2)
        self.review(winner).raise_for_status()
        self.assertEqual(self.submit(self.dev, "2.0.0", "1.0.0").status_code, 409)
        self.assertEqual(self.dev.get(self.root + "/plugins/demo/latest").json()["version"], winner)
        self.submit(self.dev, "2.0.0", winner).raise_for_status()

    def test_push_device_and_permission_recheck(self):
        self.create()
        terminal = TestClient(self.server.app, base_url=self.server.ORIGIN)
        self.addCleanup(terminal.close)
        grant = terminal.post("/api/device/start", json=dict(name="dev terminal", publish=True)).json()
        self.dev.post("/api/device/approve", json=dict(code=grant["user_code"], action="approve")).raise_for_status()
        token = terminal.post("/api/device/token", json={"device_code": grant["device_code"]}).json()["token"]
        terminal.headers["Authorization"] = "Bearer " + token
        args = SimpleNamespace(plugin="team/demo", manifest=self.directory/"plugin.json",
                               bundle=self.directory/"demo.zip", base_version="1.0.0")
        args.manifest.write_text(json.dumps(dict(self.meta, version="1.0.1")))
        args.bundle.write_bytes(self.bundle)

        def request(path, payload, content_type):
            result = terminal.post("/api" + path, content=payload, headers={"Content-Type": content_type})
            if not result.is_success:
                raise cli.ClientError(str(result.status_code))
            return result.json()

        with patch.object(cli, "api", request):
            cli.push(args)
            self.assertEqual(self.owner.get(self.root + "/reviews").json()[0]["status"], "pending")
            self.review("1.0.1").raise_for_status()
            args.manifest.write_text(json.dumps(dict(self.meta, version="1.0.2")))
            with self.assertRaisesRegex(cli.ClientError, "409"):
                cli.push(args)
            args.base_version = "1.0.1"
            inspect = self.server.inspect_bundle

            def revoke_during_validation(*params):
                self.grant(action="remove").raise_for_status()
                return inspect(*params)

            with patch.object(self.server, "inspect_bundle", revoke_during_validation):
                with self.assertRaisesRegex(cli.ClientError, "403"):
                    cli.push(args)
            with self.assertRaisesRegex(cli.ClientError, "403"):
                cli.push(args)
        self.submit(self.owner, "1.0.2").raise_for_status()
