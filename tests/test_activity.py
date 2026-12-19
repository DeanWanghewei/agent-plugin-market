"""Personal library and messages stay inside current resource and team permissions."""
import json
import time
import unittest

import test_sharing


class Activity(unittest.TestCase):
    setUp = test_sharing.Sharing.setUp
    member = test_sharing.Sharing.member
    create = test_sharing.Sharing.create
    link = test_sharing.Sharing.link
    revision = test_sharing.Sharing.revision
    root = test_sharing.Sharing.root
    other_team = test_sharing.Sharing.other_team
    p = test_sharing.Sharing.p
    path = p + "/activity"

    def messages(self, client):
        return client.get("/api/me/activity").raise_for_status().json()

    def library(self, client, view, **params):
        rows = client.get("/api/catalog", params=dict(visible=True, personal=view, **params)).raise_for_status().json()
        return [row["manifest"]["name"] for row in rows]

    def test_library_and_subscription_follow_current_permissions(self):
        self.create("platform").raise_for_status()
        self.create("platform", name="demo").raise_for_status()
        def save(**body):
            return self.dev.put(self.path, json=dict(account="dev", **body)).raise_for_status().json()

        self.assertFalse(save(viewed="1.0.0")["starred"])
        self.assertTrue(save(starred=True)["starred"])
        self.assertTrue(save(subscribed=True)["subscribed"])
        self.assertEqual(self.messages(self.dev)["system"], [])
        self.assertEqual(self.dev.put(self.path, json=dict(account="peer", starred=False)).status_code, 409)
        self.dev.put(self.root + "/plugins/demo/activity", json=dict(account="dev", viewed="1.0.0")).raise_for_status()
        self.assertEqual(self.library(self.dev, "recent", order="recent", limit=1), ["demo"])
        for view in ("starred", "subscribed", "recent"):
            self.assertEqual(self.library(self.dev, view, q="team/story"), ["story"])
            self.assertEqual(self.library(self.peer, view), [])
        self.create(version="1.10.0", intent="update", revision=self.revision()).raise_for_status()
        save(viewed="1.0.0")
        self.assertEqual(self.messages(self.dev)["system"][0]["version"], "1.10.0")
        save(viewed="1.10.0")
        self.assertFalse(self.messages(self.dev)["system"])
        self.assertFalse(save(subscribed=False)["subscribed"])
        self.assertEqual(self.library(self.dev, "subscribed"), [])
        save(subscribed=True)
        self.create(version="2.0.0", intent="update", revision=self.revision()).raise_for_status()
        self.owner.put(self.p + "/access", json=dict(scope="restricted", revision=self.revision())).raise_for_status()
        self.assertFalse(self.messages(self.dev)["system"])
        for view in ("starred", "subscribed", "recent"):
            self.assertEqual(self.library(self.dev, view, q="team/story"), [])
        self.assertEqual(self.dev.put(self.path, json=dict(account="dev", starred=True)).status_code, 404)

    def test_requests_and_invitation_expiry(self):
        req = self.other.post("/api/team-requests", json=dict(requested_slug="beta", label="Beta", purpose="test")).json()
        self.assertEqual(self.messages(self.admin)["pending"][0]["kind"], "create")
        self.assertFalse(self.messages(self.owner)["pending"])
        self.admin.post(f"/api/admin/team-requests/{req['id']}/decision", json=dict(decision="approve")).raise_for_status()
        self.assertEqual(self.messages(self.other)["related"][0]["status"], "approved")
        self.other.put(self.other_team + "/settings",
                       json=dict(revision=1, allow_join_requests=True, accept_invitations=True)).raise_for_status()
        self.dev.post(self.other_team + "/join-requests", json=dict(reason="test")).raise_for_status()
        self.assertEqual(self.messages(self.other)["pending"][0]["kind"], "join")
        self.assertFalse(self.messages(self.admin)["pending"])
        self.create().raise_for_status()
        self.owner.post(self.p + "/team-grants/batch",
                        json=dict(action="invite", revision=self.revision(), target_ids=["beta"])).raise_for_status()
        self.assertEqual({m["kind"] for m in self.messages(self.other)["pending"]}, {"invite", "join"})
        with self.server.database(write=True) as db:
            db.execute("UPDATE release_team_grants SET expires_at=?", (time.time() - 1,))
        self.assertEqual([m["kind"] for m in self.messages(self.other)["pending"]], ["join"])
        self.assertEqual(self.messages(self.owner)["related"][0]["status"], "expired")
        self.assertFalse(self.messages(self.peer)["related"])

    def test_personal_and_claimed_shares(self):
        self.create(user_ids=["dev"]).raise_for_status()
        self.other.post("/api/share/claim", json=dict(token=self.link()["token"])).raise_for_status()
        self.assertEqual(self.library(self.dev, "shared"), ["story"])
        self.assertEqual(self.library(self.dev, "claimed"), [])
        self.assertEqual(self.library(self.other, "claimed"), ["story"])
        self.assertEqual(self.messages(self.dev)["related"][0]["kind"], "personal")
        self.owner.put(self.p + "/access", json=dict(scope="restricted", revision=self.revision(),
                                                   revoke_all=True, confirm_personal=True)).raise_for_status()
        self.assertFalse(self.messages(self.dev)["related"])
        self.assertEqual(self.library(self.dev, "shared"), [])
        self.assertEqual(self.library(self.other, "claimed"), [])

    def test_recent_events_belong_only_to_the_user_who_succeeded(self):
        self.create("team").raise_for_status()
        event = dict(name="story", version="1.0.0", id="a"*32, agent="codex")
        for client, stage in [(self.dev, "installed"), (self.peer, "failed")]:
            client.post(self.root + "/events", json=dict(event, stage=stage)).raise_for_status()
        self.assertEqual(self.library(self.dev, "recent"), ["story"])
        self.assertEqual(self.library(self.peer, "recent"), [])
        self.assertEqual(self.library(self.admin, "recent"), [])
        self.member("dev", "remove")
        self.assertEqual(self.library(self.dev, "recent"), [])

    def test_collaboration_and_revocation(self):
        self.create().raise_for_status()
        endpoint = self.p + "/maintainers"
        self.owner.put(endpoint, json=dict(username="other", action="add")).raise_for_status()
        meta = dict(type="role", name="story", version="1.0.1", schemaVersion=1, title="Story", description="Sample")
        self.other.post(self.root + "/v2/releases", data=dict(manifest=json.dumps(meta), base_version="1.0.0",
            intent="update", revision=self.revision(), document="changed", release_notes="update")).raise_for_status()
        self.assertEqual(self.messages(self.owner)["pending"][0]["kind"], "review")
        self.assertFalse(self.messages(self.peer)["pending"])
        row = self.owner.get(self.root + "/reviews").json()[0]
        self.owner.post(self.root + "/releases/story/1.0.1/review", json=dict(decision="reject",
            sha256=row["descriptor"]["sha256"], note="fix")).raise_for_status()
        self.assertFalse(self.messages(self.owner)["pending"])
        self.assertEqual(self.messages(self.other)["related"][0]["status"], "rejected")
        self.owner.put(endpoint, json=dict(username="other", action="remove")).raise_for_status()
        self.assertFalse(self.messages(self.other)["related"])
