"""Shared publication against a temporary SQLite market and isolated sessions."""
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import time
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
        extra.setdefault("release_notes", "更新示例")
        data = dict(manifest=json.dumps(dict(self.meta, version=version)), **extra)
        if client is self.owner:
            data.setdefault("publish_now", "true")
        if base is not None:
            data["base_version"] = base
        files = {} if "preview_token" in data else {"bundle": ("demo.zip", self.bundle)}
        return client.post(self.root + "/releases", data=data, files=files)

    def review(self, version, decision="publish", client=None):
        row = next(r for r in self.admin.get(self.root + "/reviews").json() if r["version"] == version)
        return (client or self.owner).post(self.root + "/releases/demo/" + version + "/review",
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
        self.assertEqual(self.grant().json(), ["dev"])

    def test_shared_release_requires_current_audience(self):
        self.create()
        self.submit(self.dev, "1.1.0", "1.0.0").raise_for_status()
        plugin = self.root + "/plugins/demo"
        rev = self.owner.get(plugin + "/access").json()["revision"]
        self.owner.post(plugin + "/links", json=dict(revision=rev)).raise_for_status()
        self.assertEqual(self.review("1.1.0").status_code, 409)
        ctx = self.owner.get(plugin + "/publication-context").json()
        self.assertTrue(ctx["has_shares"])
        state = self.owner.get(plugin + "/access").json()
        self.assertTrue(state["versions"][0]["link"])
        self.assertEqual(state["versions"][0]["grants"], [])
        row = self.owner.get(self.root + "/reviews").json()[0]
        self.assertTrue(row["shares"][0]["link"])
        change = dict(username="peer", action="add", revision=rev)
        self.assertEqual(self.owner.put(self.path, json=change).status_code, 409)
        change["revision"] = ctx["revision"]
        result = self.owner.put(self.path, json=change).raise_for_status().json()
        self.assertGreater(result["revision"], ctx["revision"])
        self.owner.post(self.root + "/releases/demo/1.1.0/review",
                        json=dict(decision="publish", revision=result["revision"],
                                  sha256=row["descriptor"]["sha256"], note="checked")).raise_for_status()

        legacy = self.submit(self.owner, "1.2.0", "1.1.0")
        self.assertEqual(legacy.status_code, 409)
        self.assertIn("分享", legacy.json()["detail"])
        terminal = self.device(self.owner)
        ctx = terminal.get(plugin + "/publication-context").json()
        fields = dict(intent="update", release_notes="改进示例", revision=ctx["revision"], base_version="1.1.0",
                      manifest=json.dumps(dict(self.meta, version="1.2.0")))
        files = {"bundle": ("demo.zip", self.bundle)}
        url = self.root + "/v2/push"
        self.assertEqual(terminal.post(url, data=fields, files=files).status_code, 409)
        fields["confirmed_scope"] = ctx["scope"]
        self.assertEqual(terminal.post(url, data=fields, files=files).json()["status"], "published")

    def test_disabled_maintainer_remains_removable(self):
        self.create()
        self.admin.put("/api/admin/users/dev/status", json=dict(disabled=True, reason="test")).raise_for_status()
        details = self.owner.get(self.path + "?details=1").json()
        self.assertEqual(details["disabled"], ["dev"])
        self.assertEqual(self.owner.get(self.root + "/plugins/demo/access").json()["maintainers"], ["dev"])
        self.assertEqual(self.grant("dev", "remove").json(), [])

    def test_pending_version_visible_only_to_maintainers(self):
        self.create()
        self.submit(self.dev, "1.0.1", "1.0.0").raise_for_status()
        release = self.root + "/releases/demo/1.0.0"
        context = self.root + "/plugins/demo/publication-context"
        headers = {"X-AGPM-Changelog": "all"}
        for client in (self.owner, self.dev):
            detail = client.get(release, headers=headers).json()
            self.assertEqual(detail.get("pending_version"), "1.0.1")
            self.assertEqual(detail["versions"], ["1.0.0"])
            self.assertEqual(client.get(context).json()["pending_version"], "1.0.1")
        peer_detail = self.peer.get(release, headers=headers)
        peer_detail.raise_for_status()
        self.assertNotIn("pending_version", peer_detail.json())
        self.assertEqual(self.peer.get(context).status_code, 403)
        files = {"bundle": ("demo.zip", self.bundle)}
        self.assertEqual(self.owner.post(self.root + "/preview", files=files).json()["choices"][0]["pending_version"], "1.0.1")
        self.assertNotIn("pending_version", self.peer.post(self.root + "/preview", files=files).json()["choices"][0])
        self.review("1.0.1", "reject").raise_for_status()
        self.assertIsNone(self.owner.get(context).json().get("pending_version"))
        self.assertIsNone(self.dev.get(release, headers=headers).json().get("pending_version"))

    def test_review_rechecks_the_displayed_fallback_version(self):
        self.create()
        row = self.owner.get(self.root + "/reviews").json()[0]
        self.submit(self.owner, "1.1.0", "1.0.0").raise_for_status()
        url = self.root + "/releases/demo/1.0.0/review"
        for action in ("withdraw", "revoke"):
            response = self.owner.post(url, json=dict(decision=action, note="pause",
                revision=row["revision"], sha256=row["descriptor"]["sha256"]))
            self.assertEqual(response.status_code, 409)
        # Old clients without a displayed fallback keep the previous protocol.
        self.review("1.0.0", "withdraw").raise_for_status()

    def test_external_collaboration_is_resource_scoped(self):
        self.create()
        self.assertEqual(self.grant("other").json(), ["dev", "other"])
        self.assertEqual(self.other.get("/api/me").json()["tenants"], [])
        path = self.root + "/releases/demo/1.0.0"
        self.assertTrue(self.other.get(path).json()["maintainer"])
        self.assertTrue(self.other.get("/api/me/resources").json()[0]["maintainer"])
        self.assertEqual(self.other.get(self.root + "/plugins").status_code, 404)
        self.assertEqual(self.other.post(self.root + "/preview", data={"source": "private"}).status_code, 403)
        self.assertEqual(self.other.post(self.root + "/releases", data={"manifest": '{"name":"new"}'}).status_code, 403)
        self.assertEqual(self.submit(self.other, "1.0.1", "1.0.0", publish_now="true").status_code, 403)
        token = self.other.post(self.root + "/preview", files={"bundle": ("demo.zip", self.bundle)}).json()["token"]
        for notes in ("  ", "x" * 2001):
            result = self.submit(self.other, "1.0.1", "1.0.0", preview_token=token, release_notes=notes)
            self.assertEqual(result.status_code, 422)
        result = self.submit(self.other, "1.0.1", "1.0.0", preview_token=token, release_notes="  修复 <示例> ")
        self.assertEqual(result.json()["status"], "pending")
        rows = self.other.get(self.root + "/reviews").json()
        self.assertEqual(rows[0]["descriptor"]["releaseNotes"], "修复 <示例>")
        self.other.get(path + "/review-artifact").raise_for_status()
        self.review("1.0.1").raise_for_status()
        self.assertEqual(json.loads(self.other.get(path).json()["descriptor"])["releaseNotes"], "更新示例")
        self.grant("other", "remove").raise_for_status()
        for url in (path, path + "/review-artifact", self.root + "/reviews"):
            self.assertEqual(self.other.get(url).status_code, 404)
        self.assertEqual(self.submit(self.other, "1.0.2", "1.0.1").status_code, 404)

    def test_external_collaborators_do_not_affect_team_metrics(self):
        self.create()
        self.grant("other").raise_for_status()
        event = dict(name="demo", version="1.0.0", agent="codex", stage="installed", id="a"*32)
        for client in (self.dev, self.other):
            client.post(self.root + "/events", json=event).raise_for_status()
        self.assertNotIn("installs30d", self.other.get("/api/me/resources").json()[0])
        self.assertEqual(self.owner.get("/api/me/resources").json()[0]["installs30d"], 1)

    def test_only_web_detail_needs_full_history(self):
        self.create()
        self.submit(self.owner, "1.1.0", "1.0.0", release_notes="修复说明").raise_for_status()
        path = self.root + "/releases/demo/1.0.0"
        self.assertNotIn("versionNotes", self.dev.get(path).json())
        detail = self.dev.get(path, headers={"X-AGPM-Changelog": "all"}).json()
        self.assertEqual(detail["versionNotes"], {"1.0.0": "更新示例", "1.1.0": "修复说明"})
        self.review("1.1.0", "withdraw").raise_for_status()
        detail = self.dev.get(path, headers={"X-AGPM-Changelog": "all"}).json()
        self.assertEqual(detail["versionNotes"], {"1.0.0": "更新示例"})

    def test_migrate_member_grants(self):
        self.create()
        with self.server.database(write=True) as db:
            db.execute("DROP TRIGGER revoke_maintainers_on_leave")
            db.execute("DROP TABLE plugin_maintainers")
            db.execute("""CREATE TABLE plugin_maintainers(tenant, name, user, PRIMARY KEY(tenant,name,user),
                FOREIGN KEY(tenant,user) REFERENCES members(tenant,user) ON DELETE CASCADE)""")
            db.execute("INSERT INTO plugin_maintainers VALUES('team','demo','dev')")
            for _ in range(2):
                self.server.access.migrate_maintainers(db)
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(self.grant("other").json(), ["dev", "other"])
        self.member("dev", "remove")
        self.assertEqual(self.owner.get(self.path).json(), ["other"])

    def test_owner_controls_and_tenant_boundary(self):
        self.create()
        self.assertEqual(self.grant().json(), ["dev"])
        for client in (self.dev, self.admin, self.peer):
            self.assertEqual(client.get(self.path).status_code, 403)
            self.assertEqual(client.put(self.path, json=dict(username="peer", action="add")).status_code, 403)
        self.assertEqual(self.grant("owner").status_code, 422)
        self.assertEqual(self.grant("missing").status_code, 422)
        self.assertEqual(self.dev.post(self.root + "/preview", data={"source": "private"}).status_code, 403)
        self.assertEqual(self.submit(self.peer, "1.0.1", "1.0.0").status_code, 403)
        self.assertEqual(self.submit(self.dev, "1.0.1", "1.0.0", publish_now="true").status_code, 403)
        self.assertEqual(self.dev.post(self.root + "/releases", data={"manifest": '{"name":"new"}'}).status_code, 403)
        self.admin.post("/api/admin/tenants", json=dict(id="second", label="Team 2", admin="admin")).raise_for_status()
        self.admin.put("/api/t/second/members", json=dict(username="dev", role="member")).raise_for_status()
        data = dict(manifest=json.dumps(self.meta), base_version="none", publish_now="true")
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
        path = self.root + "/plugins/demo/owner"
        self.assertEqual(self.admin.put(path, json={"username": "peer"}).status_code, 403)
        self.owner.put(path, json={"username": "peer"}).raise_for_status()
        self.assertEqual(self.peer.get(self.path).json(), [])
        self.assertEqual(self.grant().status_code, 403)
        self.assertEqual(self.submit(self.owner, "1.0.1", "1.0.0").status_code, 403)

    def test_document_collaborators_submit_for_owner_review(self):
        # JSON decoding uses the last occurrence. The signed descriptor is canonical.
        manifest = ('{"type":"skill","type":"role","name":"demo","version":"1.0.0",'
                    '"schemaVersion":1,"title":"Demo","description":"Sample"}')
        self.owner.post(self.root + "/releases", data=dict(manifest=manifest, document="demo", publish_now="true")).raise_for_status()
        self.assertEqual(self.grant().raise_for_status().json(), ["dev"])
        self.assertEqual(self.admin.get(self.path).status_code, 403)
        self.assertEqual(self.dev.put(self.path, json=dict(username="peer", action="add")).status_code, 403)
        path = self.root + "/releases/demo/1.0.0/document?review=true"
        self.assertEqual(self.dev.get(path).json()["suggestion"], "1.0.1")
        ctx = self.dev.get(self.root + "/plugins/demo/publication-context").json()
        data = dict(manifest=manifest.replace("1.0.0", "1.0.1"), document="draft", intent="update", release_notes="更新示例",
                    revision=ctx["revision"], base_version="1.0.0")
        url = self.root + "/v2/releases"
        self.assertEqual(self.dev.post(url, data=dict(data, publish_now="true")).status_code, 403)
        self.assertEqual(self.dev.post(url, data=data).raise_for_status().json()["status"], "pending")
        self.assertEqual(self.review("1.0.1", client=self.dev).status_code, 403)
        self.review("1.0.1").raise_for_status()
        self.grant(action="remove").raise_for_status()
        self.assertEqual(self.dev.get(path).status_code, 404)
        self.assertEqual(self.dev.post(url, data=data).status_code, 403)

    def test_owner_demoted_to_read_only(self):
        self.create()
        self.assertEqual(self.admin.put(self.root + "/members", json=dict(username="owner", role="reviewer")).status_code, 409)
        # Simulate an orphaned owner from a pre-migration database.
        with self.server.database(write=True) as db:
            db.execute("UPDATE members SET role='reviewer' WHERE user='owner'")
        self.assertEqual(self.grant("peer").status_code, 403)
        self.assertEqual(self.submit(self.owner, "1.0.1", "1.0.0").status_code, 403)
        preview = self.owner.post(self.root + "/preview", files={"bundle": ("demo.zip", self.bundle)})
        self.assertEqual(preview.status_code, 403)
        self.member("owner", "publisher")
        self.assertEqual(self.owner.get(self.path).json(), ["dev"])

    def test_admin_recovers_ownership_after_removal(self):
        self.create()
        self.submit(self.dev, "1.1.0", "1.0.0").raise_for_status()
        self.assertEqual(self.admin.put(self.root + "/members", json=dict(username="owner", role="remove")).status_code, 409)
        # Simulate an orphaned owner from a pre-migration database.
        with self.server.database(write=True) as db:
            db.execute("DELETE FROM members WHERE user='owner'")
        path = self.root + "/plugins/demo/owner"
        body = dict(username="peer", note="offboarding")
        self.assertEqual(self.peer.put(path, json=body).status_code, 403)
        self.assertEqual(self.admin.put(path, json=dict(username="peer")).status_code, 403)
        self.admin.put(path, json=body).raise_for_status()
        self.review("1.1.0", client=self.peer).raise_for_status()
        with self.server.database() as db:
            self.assertIn("offboarding", db.execute("SELECT target FROM audit WHERE action='transfer_owner'").fetchone()[0])

    def test_member_cannot_exercise_owner_powers(self):
        self.create("mcp")
        self.assertEqual(self.admin.put(self.root + "/members", json=dict(username="owner", role="member")).status_code, 409)
        # Simulate an orphaned owner from a pre-migration database.
        with self.server.database(write=True) as db:
            db.execute("UPDATE members SET role='member' WHERE user='owner'")
        self.assertEqual(self.submit(self.owner, "1.1.0", "1.0.0", publish_now="true").status_code, 403)
        self.assertEqual(self.grant("peer").status_code, 403)
        self.submit(self.dev, "1.1.0", "1.0.0").raise_for_status()
        self.assertEqual(self.review("1.1.0").status_code, 403)
        self.review("1.1.0", "reject", self.admin).raise_for_status()

    def test_single_pending_even_for_legacy_push(self):
        self.create()
        self.grant(action="remove").raise_for_status()
        cli = self.device(self.owner, direct=False)
        def push(version):
            return cli.post(self.root + "/push", data=dict(manifest=json.dumps(dict(self.meta, version=version)), release_notes="更新示例"),
                            files={"bundle": ("demo.zip", self.bundle)})
        self.assertEqual(push("1.1.0").json()["status"], "pending")
        self.assertEqual(push("1.2.0").status_code, 409)
        self.review("1.1.0", "reject", self.admin).raise_for_status()
        push("1.2.0").raise_for_status()

    def test_extension_fields_do_not_block_review(self):
        self.create()
        self.meta["references"]="manual"
        self.submit(self.dev,"1.0.1","1.0.0").raise_for_status()
        self.review("1.0.1","reject",self.admin).raise_for_status()

    def test_revoke_hidden_before_restoring(self):
        self.create()
        self.submit(self.owner, "1.1.0", "1.0.0").raise_for_status()
        path = self.root + "/plugins/demo/visibility"
        self.admin.put(path, json=dict(hidden=True, note="pause")).raise_for_status()
        self.review("1.1.0", "revoke", self.admin).raise_for_status()
        revision = self.admin.get(self.root+"/reviews").json()[0]["revision"]
        self.assertEqual(self.admin.put(path, json=dict(hidden=False, note="done")).status_code,409)
        self.admin.put(path, json=dict(hidden=False, note="done", revision=revision)).raise_for_status()
        self.assertEqual(self.peer.get(self.root + "/plugins/demo/latest").json()["version"], "1.0.0")
        self.assertEqual(self.peer.get(self.root + "/releases/demo/1.1.0").status_code, 404)

    def test_latest_base_after_maintainer_removed(self):
        self.create()
        self.submit(self.dev, "1.1.0", "1.0.0").raise_for_status()
        self.review("1.1.0").raise_for_status()
        self.grant(action="remove").raise_for_status()
        self.submit(self.owner, "1.2.0").raise_for_status()
        rows = self.dev.get(self.root + "/reviews").json()
        self.assertEqual(rows, [])
        self.assertEqual(self.owner.get(self.root + "/releases/demo/1.0.0").json()["current_version"], "1.2.0")
        preview = self.owner.post(self.root + "/preview", files={"bundle": ("demo.zip", self.bundle)}).json()
        self.assertEqual(preview["choices"][0]["current_version"], "1.2.0")

    def test_legacy_pending_before_first_grant(self):
        self.create()
        self.grant(action="remove").raise_for_status()
        for version in ("1.1.0", "1.2.0"):
            self.submit(self.owner, version).raise_for_status()
        with self.server.database(write=True) as db:
            for version in ("1.1.0", "1.2.0"):
                db.execute("UPDATE releases SET status='pending',signature='' WHERE version=?", (version,))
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
        self.assertEqual(self.peer.post(path + "/review", json=dict(decision="publish", note="ok")).status_code, 403)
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
        if next(r.json()["status"] for r in results if r.is_success) == "pending":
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
                               bundle=self.directory/"demo.zip", release_notes="更新示例", base_version="1.0.0")
        args.manifest.write_text(json.dumps(dict(self.meta, version="1.0.1")))
        args.bundle.write_bytes(self.bundle)

        def request(path, payload=None, content_type=None):
            if payload is None:
                response = terminal.get("/api" + path)
                if not response.is_success:
                    raise cli.ClientError(str(response.status_code))
                return response.json()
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

    def device(self, browser, direct=True, loopback=False):
        client = TestClient(self.server.app, base_url=self.server.ORIGIN)
        self.addCleanup(client.close)
        grant = client.post("/api/device/start", json=dict(name="Test CLI", publish=True)).json()
        consent = dict(code=grant["user_code"], action="approve", direct=direct, loopback=loopback)
        mismatch = dict(consent, account="wrong-account")
        self.assertEqual(browser.post("/api/device/approve", json=mismatch).status_code, 409)
        reply = browser.post("/api/device/approve", json=consent).json()
        exchange = dict(device_code=grant["device_code"])
        if loopback:
            self.assertEqual(client.post("/api/device/token", json=exchange).json()["status"], "pending")
            bad = dict(exchange, proof="invalid")
            self.assertEqual(client.post("/api/device/token", json=bad).status_code, 403)
            exchange["proof"] = reply["proof"]
        token = client.post("/api/device/token", json=exchange).json()["token"]
        self.assertEqual(client.post("/api/device/token", json=exchange).json()["status"], "expired")
        client.headers["Authorization"] = "Bearer " + token
        return client

    def test_sliding_sessions_and_expiration(self):
        cli = self.device(self.owner, loopback=True)
        ttl = 30 * 86400
        start = time.time()
        with self.server.database(write=True) as db:
            for row in db.execute("SELECT expires FROM sessions WHERE user='owner'"):
                self.assertAlmostEqual(row["expires"], start + ttl, delta=10)
            db.execute("UPDATE sessions SET expires=? WHERE user='owner'", (start + 600,))
        response = self.owner.get("/api/me")
        self.assertIn(f"Max-Age={ttl}", response.headers["set-cookie"])
        self.assertNotIn("set-cookie", cli.get("/api/me").headers)
        session = self.owner.get("/api/sessions").json()[0]
        self.assertAlmostEqual(session["expires"], start + ttl, delta=10)
        self.owner.delete("/api/sessions/" + session["id"]).raise_for_status()
        self.assertEqual(cli.get("/api/me").status_code, 401)
        with self.server.database(write=True) as db:
            db.execute("UPDATE sessions SET expires=? WHERE user='owner'", (start - 1,))
        self.assertEqual(self.owner.get("/api/me").status_code, 401)

    def test_cli_first_publish_scope(self):
        sample = self.owner.get("/api/examples/issue-summary.zip").content
        meta = self.server.candidates(archive(sample))[0]["manifest"]
        args = SimpleNamespace(plugin="team/issue-summary", manifest=self.directory / "plugin.json",
                               bundle=self.directory / "demo.zip", access=None)
        args.manifest.write_text(json.dumps(meta))
        args.bundle.write_bytes(sample)
        created = dict(name=meta["name"], version=meta["version"], status="published")
        with patch.object(cli.sys.stdin, "isatty", return_value=False), \
                patch.object(cli, "api", return_value={"intent":"create"}) as api:
            with self.assertRaisesRegex(cli.ClientError, "--access"):
                cli.push(args)
            api.assert_called_once_with("/t/team/plugins/issue-summary/publication-context")
        for access, answer, expected in ((None, "", "team"), (None, "platform", "platform"),
                                         ("restricted", "", "restricted"), ("platform", "", "platform")):
            args.access = access
            with self.subTest(access=access, answer=answer), patch.object(cli.sys.stdin, "isatty", return_value=True), \
                    patch("builtins.input", return_value=answer) as prompt, \
                    patch.object(cli, "api", side_effect=[{"intent":"create"}, dict(created, scope=expected)]) as api:
                cli.push(args)
                self.assertIn(b'name="scope"\r\n\r\n' + expected.encode() + b'\r\n', api.call_args.args[1])
                if access:
                    prompt.assert_not_called()
                else:
                    self.assertIn("[team]", prompt.call_args.args[0])

    def test_cli_creates_and_signs_first_release(self):
        sample = self.owner.get("/api/examples/issue-summary.zip").content
        files = {"bundle": ("demo.zip", sample)}
        meta = self.server.candidates(archive(sample))[0]["manifest"]
        def push(client):
            return client.post(self.root + "/push", data=dict(manifest=json.dumps(meta), release_notes="更新示例"), files=files)
        self.assertEqual(push(self.device(self.owner, direct=False)).status_code, 403)
        self.assertEqual(push(self.device(self.dev)).status_code, 403)
        terminal = self.device(self.owner, loopback=True)
        self.assertEqual(push(terminal).json()["status"], "published")
        self.assertTrue(self.owner.get(self.root + "/plugins").json()[0]["owned"])
        meta["version"] = "1.0.1"
        self.assertEqual(push(self.device(self.admin)).status_code, 403)
        self.assertEqual(push(terminal).json()["status"], "published")
        result = self.dev.get(self.root + "/releases/issue-summary/1.0.1").json()
        self.assertTrue(result["signature"])

    def test_hide_blocks_all_distribution_and_new_publishes(self):
        self.create()
        self.submit(self.owner, "1.1.0", "1.0.0").raise_for_status()
        self.submit(self.owner, "1.2.0", "1.1.0").raise_for_status()
        self.review("1.0.0", "withdraw", self.admin).raise_for_status()
        self.submit(self.dev, "1.3.0", "1.2.0").raise_for_status()
        self.assertEqual(self.review("1.3.0", client=self.admin).status_code, 403)
        self.assertEqual(self.review("1.3.0", "reject", self.peer).status_code, 403)
        path = self.root + "/plugins/demo/visibility"
        hide = dict(hidden=True, note="pause")
        self.assertEqual(self.owner.put(path, json=hide).status_code, 404)
        self.admin.put(path, json=hide).raise_for_status()
        self.assertEqual(self.peer.get(self.root + "/plugins").json(), [])
        for suffix in ("/plugins/demo/latest", "/plugins/demo/comments", "/releases/demo/1.1.0",
                       "/releases/demo/1.2.0/artifact", "/releases/demo/1.2.0/review-artifact"):
            self.assertEqual(self.peer.get(self.root + suffix).status_code, 404)
        self.assertEqual(self.review("1.3.0").status_code, 409)
        self.assertEqual(self.submit(self.owner, "1.4.0", "none").status_code, 409)
        revision = self.admin.get(self.root+"/reviews").json()[0]["revision"]
        self.assertEqual(self.admin.put(path, json=dict(hidden=False, note="restore")).status_code,409)
        self.admin.put(path, json=dict(hidden=False, note="restore", revision=revision)).raise_for_status()
        self.assertEqual(self.peer.get(self.root + "/releases/demo/1.0.0").status_code, 404)
        self.assertEqual(self.peer.get(self.root + "/plugins/demo/latest").json()["version"], "1.2.0")
        self.review("1.3.0").raise_for_status()
