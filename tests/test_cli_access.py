"""Device consent and owner-only scope changes on a disposable market."""
import json
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

import test_sharing
from agpm import cli


class AccessTests(unittest.TestCase):
    setUp = test_sharing.Sharing.setUp
    member = test_sharing.Sharing.member
    create = test_sharing.Sharing.create
    device = test_sharing.Sharing.device
    revision = test_sharing.Sharing.revision
    link = test_sharing.Sharing.link
    root = test_sharing.Sharing.root
    p = test_sharing.Sharing.p
    path = p + "/access"

    def authorize(self, browser, publish=False):
        client = TestClient(self.server.app, base_url=self.server.ORIGIN)
        self.addCleanup(client.close)
        grant = client.post("/api/device/start", json=dict(name="test", publish=publish, manage_access=True)).json()
        approval = "/api/device/approve"
        data = dict(code=grant["user_code"], action="inspect")
        self.assertTrue(browser.post(approval, json=data).json()["manage_access"])
        data.update(action="approve", direct=publish)
        self.assertEqual(browser.post(approval, json=data).status_code, 409)
        browser.post(approval, json=dict(data, manage_access=True)).raise_for_status()
        result = client.post("/api/device/token", json=dict(device_code=grant["device_code"])).json()
        client.headers["Authorization"] = "Bearer " + result["token"]
        return client

    def test_legacy_approval_cannot_grant_access(self):
        grant = self.owner.post("/api/device/start", json=dict(name="old", manage_access=True)).json()
        with self.server.database(write=True) as db:
            db.execute("UPDATE devices SET user='owner',can_push=0,proof=NULL WHERE code=?",
                       (self.server.token_hash(grant["user_code"]),))
        reply = self.owner.post("/api/device/token", json=dict(device_code=grant["device_code"]))
        self.assertEqual(reply.json().get("status"), "denied")

    def test_legacy_exchange_keeps_previous_login(self):
        start = dict(user_code="12345678", device_code="fixture", interval=0, manage_access=True)
        with patch.object(cli, "api", side_effect=[start, dict(status="approved", token="fixture")]), \
                patch.object(cli, "login_browser") as browser, patch.object(cli, "lock") as lock, \
                patch.object(cli, "save_json"), patch.object(cli, "forget_legacy"):
            browser.return_value.__enter__.return_value = None
            with self.assertRaisesRegex(cli.ClientError, "未授予"):
                cli.login(manage_access=True, no_browser=True)
            lock.assert_not_called()

    def test_independent_permissions(self):
        self.create().raise_for_status()
        for terminal in (self.device(self.owner), self.authorize(self.admin)):
            self.assertEqual(terminal.get(self.path).status_code, 403)
            self.assertEqual(terminal.put(self.path, json=dict(scope="team", revision=self.revision())).status_code, 403)
        terminal = self.authorize(self.owner)
        self.assertEqual(terminal.get(self.p + "/publication-context").status_code, 403)
        self.assertEqual(terminal.post(self.p + "/links", json=dict(revision=self.revision())).status_code, 403)
        both = self.authorize(self.owner, publish=True)
        both.get(self.p + "/publication-context").raise_for_status()
        both.get(self.path).raise_for_status()

    def test_revision_publication_and_revoke(self):
        self.create().raise_for_status()
        terminal = self.authorize(self.owner)
        body = dict(scope="platform", revision=self.revision())
        self.assertEqual(terminal.put(self.path, json=body).status_code, 422)
        self.link()
        body.update(confirm_platform=True)
        self.assertEqual(terminal.put(self.path, json=body).status_code, 409)
        body.update(revision=self.revision())
        terminal.put(self.path, json=body).raise_for_status()
        terminal.put(self.path, json=dict(scope="team", revision=self.revision())).raise_for_status()
        self.assertTrue(terminal.get(self.path).json()["sharingState"]["links"])
        terminal.put(self.path, json=dict(scope="team", revision=self.revision(), revoke_all=True)).raise_for_status()
        self.assertFalse(terminal.get(self.path).json()["sharingState"]["links"])

    def test_commands(self):
        self.create(scope="platform").raise_for_status()
        terminal = self.authorize(self.owner)

        def request(path, body=None, method="GET"):
            return terminal.request(method, "/api" + path, json=body).raise_for_status().json()

        def run(*args):
            cli.access_command(cli.build_parser().parse_args(["access", *args]))

        with patch.object(cli, "api", side_effect=request), patch("sys.stdin.isatty", return_value=False):
            run("get", "team/story")
            with self.assertRaises(cli.ClientError):
                run("set", "team/story@1.0.0", "--scope", "team", "--yes")
            with self.assertRaisesRegex(cli.ClientError, "--yes"):
                run("set", "team/story", "--scope", "team")
            self.assertEqual(terminal.get(self.path).json()["scope"], "platform")
            run("set", "team/story", "--scope", "team", "--yes")
            with self.assertRaisesRegex(cli.ClientError, "--confirm-platform"):
                run("set", "team/story", "--scope", "platform", "--yes")
            self.assertEqual(terminal.get(self.path).json()["scope"], "team")
            run("set", "team/story", "--scope", "platform", "--yes", "--confirm-platform")
            self.assertEqual(terminal.get(self.path).json()["scope"], "platform")

    def test_personal_grants_require_publish_and_revocation_confirmation(self):
        self.create(user_ids=["other"]).raise_for_status()
        terminal = self.authorize(self.owner, publish=True)
        context = terminal.get(self.p + "/publication-context").json()
        self.assertTrue(context["has_shares"])
        self.assertNotIn("other", str(context))
        self.assertNotIn("other", self.dev.get(self.root + "/reviews").text)
        self.assertNotIn("other", self.other.get("/api/catalog?visible=true").text)
        self.assertEqual(self.device(self.owner).get(self.path).status_code, 403)
        self.assertEqual(terminal.put(self.p + "/audience", json=dict(
            scope="team", user_ids=["dev"], revision=context["revision"])).status_code, 403)
        meta = dict(name="story", type="role", schemaVersion=1, title="Story", description="Sample", version="1.1.0")
        files = {"bundle": ("story.zip", self.server.document_bundle(meta, "Update"))}
        fields = dict(intent="update", manifest=json.dumps(meta), revision=context["revision"], release_notes="Update")
        url = self.root + "/v2/push"
        self.assertEqual(terminal.post(url, data=fields, files=files).status_code, 409)
        fields["confirmed_scope"] = context["scope"]
        self.assertEqual(terminal.post(url, data=dict(fields, user_ids=["dev"]), files=files).status_code, 422)
        terminal.post(url, data=fields, files=files).raise_for_status()
        self.assertEqual(self.other.get(self.p + "/latest").json()["version"], "1.1.0")
        old = dict(scope="restricted", revision=self.revision(), revoke_all=True)
        self.assertEqual(terminal.put(self.path, json=old).status_code, 409)
        self.other.get(self.p + "/latest").raise_for_status()

        def request(path, body=None, method="GET"):
            return terminal.request(method, "/api" + path, json=body).raise_for_status().json()

        with patch.object(cli, "api", side_effect=request):
            cli.access_command(cli.build_parser().parse_args(
                ["access", "set", "team/story", "--scope", "restricted", "--revoke-all", "--yes"]))
        self.assertEqual(self.other.get(self.p + "/latest").status_code, 404)
