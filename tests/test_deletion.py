"""Deletion uses isolated markets, real authorization and disposable archives."""
import json
import unittest
from unittest.mock import patch

import test_sharing
from agpm import cli


class DeletionTests(unittest.TestCase):
    setUp = test_sharing.Sharing.setUp
    member = test_sharing.Sharing.member
    create = test_sharing.Sharing.create
    device = test_sharing.Sharing.device
    revision = test_sharing.Sharing.revision
    link = test_sharing.Sharing.link
    target = test_sharing.Sharing.target
    other_team = test_sharing.Sharing.other_team
    root = test_sharing.Sharing.root
    p = test_sharing.Sharing.p
    v = test_sharing.Sharing.v

    def delete(self, version="", client=None, **extra):
        target = "team/story" + ("@" + version if version else "")
        path = self.root + "/releases/story/" + version if version else self.p
        body = dict(confirm=target, revision=self.revision(), owner="owner")
        return (client or self.owner).request("DELETE", path, json=body | extra)

    def test_only_current_owner_with_confirmation(self):
        self.create().raise_for_status()
        old = self.revision()
        self.owner.put(self.p + "/maintainers", json=dict(username="peer", action="add", revision=old)).raise_for_status()
        for actor in (self.admin, self.peer, self.dev, self.device(self.owner)):
            for version in ("", "1.0.0"):
                self.assertEqual(self.delete(version, actor).status_code, 403)
            self.assertEqual(actor.get(self.p + "/deletion").status_code, 403)
        for changes in (dict(revision=old), dict(revision=None), dict(owner="peer"),
                        dict(confirm="team/story@1.0.0"), dict(confirm="beta/story")):
            self.assertEqual(self.delete(**changes).status_code, 409)
        self.assertEqual(self.delete("1.0.0").status_code, 409)
        self.assertEqual(self.delete("9.9.9").status_code, 404)
        for path in (self.p, self.v):
            response = self.owner.request("DELETE", path, json=dict(confirm="x" * 65536))
            self.assertEqual(response.status_code, 413)
        self.owner.get(self.v + "/artifact").raise_for_status()
        self.admin.put(self.p + "/visibility", json=dict(hidden=True, note="Hold")).raise_for_status()
        self.assertEqual(self.delete().status_code, 409)
        self.assertEqual(self.owner.get(self.p + "/deletion").status_code, 409)

    def test_delete_only_session_follows_ownership_and_team(self):
        self.create().raise_for_status()
        self.target()
        with patch.object(self, "root", self.other_team), patch.object(self, "owner", self.other):
            self.create().raise_for_status()
        start = self.owner.post("/api/device/start", json=dict(name="delete", can_delete=True)).json()
        self.owner.post("/api/device/approve", json=dict(code=start["user_code"], action="approve",
                                                       can_delete=True)).raise_for_status()
        token = self.owner.post("/api/device/token", json=dict(device_code=start["device_code"])).json()["token"]
        headers = {"Authorization": "Bearer " + token}
        self.assertEqual(self.owner.get(self.p + "/publication-context", headers=headers).status_code, 403)
        self.assertEqual(self.owner.get(self.p + "/access", headers=headers).status_code, 403)
        state = self.owner.get(self.p + "/deletion", headers=headers).raise_for_status().json()
        self.owner.put(self.p + "/owner", json=dict(username="peer", revision=state["revision"])).raise_for_status()
        body = dict(owner="owner", revision=state["revision"], confirm="team/story")
        self.assertEqual(self.owner.request("DELETE", self.p, json=body, headers=headers).status_code, 403)
        current = self.peer.get(self.p + "/deletion").json()
        self.peer.request("DELETE", self.p, json=dict(body, owner="peer", revision=current["revision"])).raise_for_status()
        self.other.get(self.other_team + "/releases/story/1.0.0/artifact").raise_for_status()

    def test_pending_version_and_pinned_reference(self):
        self.create().raise_for_status()
        meta = dict(name="parent", type="workflow", version="1.0.0", title="Parent",
                    description="Sample", schemaVersion=1, references=["story@1.0.0"])
        self.owner.post(self.root + "/v2/releases", data=dict(manifest=json.dumps(meta), publish_now="true",
                        document="text", intent="create", scope="restricted")).raise_for_status()
        self.owner.put(self.p + "/maintainers", json=dict(username="peer", action="add")).raise_for_status()
        proposal = dict(meta, name="story", type="role", version="1.1.0")
        del proposal["references"]
        def submit():
            return self.peer.post(self.root + "/v2/releases", data=dict(manifest=json.dumps(proposal),
                                  document="Update", intent="update", revision=self.revision(),
                                  base_version="1.0.0", release_notes="Update"))

        submit().raise_for_status()
        self.delete("1.1.0").raise_for_status()
        self.assertEqual(submit().status_code, 409)
        self.assertEqual(self.owner.get("/api/me/activity").json()["pending"], [])
        self.delete().raise_for_status()
        parent = self.owner.get(self.root + "/releases/parent/1.0.0").raise_for_status().json()
        self.assertEqual(parent["references"][0]["status"], "unavailable")

    def test_deleted_highest_release_still_blocks_legacy_review_and_type_change(self):
        # Only the canonical descriptor reflects how publication handled duplicate keys.
        raw = ('{"type":"prompt","type":"role","name":"story","version":"1.0.0",'
               '"schemaVersion":1,"title":"Story","description":"Sample"}')
        self.owner.post(self.root + "/releases", data=dict(manifest=raw, document="Text", publish_now="true")).raise_for_status()
        self.create(version="1.1.0", intent="update", revision=self.revision()).raise_for_status()
        self.create(version="1.2.0", intent="update", revision=self.revision()).raise_for_status()
        # An older service could leave a lower proposal with no recorded base.
        with self.server.database(write=True) as db:
            db.execute("UPDATE releases SET status='pending',signature='' WHERE version='1.1.0'")
        self.delete("1.2.0").raise_for_status()
        pending = next(row for row in self.owner.get(self.root + "/reviews").json() if row["status"] == "pending")
        response = self.owner.post(self.root + "/releases/story/1.1.0/review", json=dict(
            decision="publish", note="ok", revision=self.revision(), sha256=pending["descriptor"]["sha256"]))
        self.assertEqual(response.status_code, 409)
        self.delete().raise_for_status()
        meta = dict(name="story", type="prompt", version="2.0.0", title="Story", description="Sample", schemaVersion=1)
        changed = self.owner.post(self.root + "/v2/releases", data=dict(manifest=json.dumps(meta), publish_now="true",
                                  document="Text", intent="create", scope="restricted"))
        self.assertEqual(changed.status_code, 409)
        self.assertIn("类型", changed.json()["detail"])

    def test_sharing_fallback_and_permanent_removal(self):
        self.target()
        self.create("team", tags=["test"], target_ids=["beta"], user_ids=["peer"]).raise_for_status()
        self.dev.post(self.p + "/comments", json=dict(body="hello")).raise_for_status()
        self.dev.put(self.p + "/activity", json=dict(account="dev", starred=True)).raise_for_status()
        self.create(version="1.10.0", intent="update", revision=self.revision()).raise_for_status()
        link = self.link()
        self.dev.post("/api/share/claim", json=dict(token=link["token"])).raise_for_status()
        inbox = self.other_team + "/share-inbox"
        invitation, = self.other.get(inbox).json()
        self.other.post(f"{inbox}/{invitation['id']}/decision", json=dict(decision="accept", scope="resource")).raise_for_status()
        rev = self.revision()
        self.delete("1.10.0").raise_for_status()
        self.assertEqual(self.delete(revision=rev).status_code, 409)
        self.assertEqual(self.other.get(self.p + "/latest").json()["version"], "1.0.0")
        self.assertIn("link", self.dev.get(self.v).json()["paths"])
        self.assertEqual(self.owner.get(self.v + "/document?review=true").json()["suggestion"], "1.10.1")
        for suffix in ("", "/artifact", "/document?review=true", "/review-artifact"):
            self.assertEqual(self.owner.get(self.root + "/releases/story/1.10.0" + suffix).status_code, 404)
        self.assertEqual(self.create(version="1.2.0", intent="update", revision=self.revision()).status_code, 409)
        self.create(version="2.0.0", intent="update", revision=self.revision()).raise_for_status()
        self.delete("1.0.0").raise_for_status()
        self.assertEqual(self.other.get(self.p + "/latest").json()["version"], "2.0.0")
        self.owner.put(self.p + "/maintainers", json=dict(username="dev", action="add", revision=self.revision())).raise_for_status()
        last = self.revision()
        self.assertEqual(self.delete().raise_for_status().json()["count"], 1)
        self.assertEqual(self.owner.get(self.root + "/reviews").json(), [])
        self.assertEqual(self.owner.get("/api/catalog?visible=true").json(), [])
        self.assertEqual(self.other.get(inbox).json(), [])
        self.assertEqual(self.dev.post("/api/share/claim", json=dict(token=link["token"])).status_code, 404)
        with self.server.database() as db:
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
            for table in ("plugin_owners", "releases", "plugin_access", "plugin_tags", "resource_activity", "comments",
                          "plugin_user_grants", "plugin_maintainers", "release_links", "link_claims"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0, table)
            self.assertEqual(db.execute("SELECT count(*) FROM audit WHERE action LIKE 'delete_%'").fetchone()[0], 3)
        self.assertEqual(self.peer.get(self.p + "/publication-context").status_code, 409)
        self.assertEqual(self.create().status_code, 409)
        self.create(version="3.0.0").raise_for_status()
        self.assertGreater(self.revision(), last)
        self.assertEqual(self.delete(revision=last).status_code, 409)
        self.assertEqual(self.other.get(self.p + "/latest").status_code, 404)

    def test_old_device_consent_never_grants_deletion(self):
        grant = self.owner.post("/api/device/start", json=dict(name="old", can_delete=True)).json()
        approval = dict(code=grant["user_code"], action="approve")
        self.assertEqual(self.owner.post("/api/device/approve", json=approval).status_code, 409)
        with self.server.database(write=True) as db:
            db.execute("UPDATE devices SET user='owner' WHERE code=?", (self.server.token_hash(grant["user_code"]),))
        reply = self.owner.post("/api/device/token", json=dict(device_code=grant["device_code"]))
        self.assertEqual(reply.json()["status"], "denied")
        with patch.object(cli, "api", return_value={}), self.assertRaisesRegex(cli.ClientError, "升级"):
            cli.login(can_delete=True)

    def test_cli_requires_explicit_scope_and_consent(self):
        def run(*args):
            cli.delete_command(cli.build_parser().parse_args(["delete", *args]))

        state = dict(owner="owner", revision=8, versions=[dict(version=v, status="published") for v in ("2.0.0", "1.0.0")])
        with patch.object(cli, "api", return_value=state) as request:
            for args in (("story", "--all"), ("team/story",), ("team/story@",), ("team/story@1.0.0", "--all")):
                with self.assertRaises(cli.ClientError):
                    run(*args)
            request.assert_not_called()
            with patch("sys.stdin.isatty", return_value=False), self.assertRaisesRegex(cli.ClientError, "--yes"):
                run("team/story@1.0.0")
            with patch("sys.stdin.isatty", return_value=True), patch("builtins.input", return_value=""), self.assertRaisesRegex(cli.ClientError, "已取消"):
                run("team/story", "--all")
            self.assertTrue(all(call.args == ("/t/team/plugins/story/deletion",) for call in request.call_args_list))
            request.side_effect = [state, dict(deleted="team/story@1.0.0", count=1)]
            run("team/story@1.0.0", "--yes")
            request.assert_called_with("/t/team/releases/story/1.0.0",
                                       dict(revision=8, owner="owner", confirm="team/story@1.0.0"), method="DELETE")
