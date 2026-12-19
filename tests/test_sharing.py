"""Isolated account, migration, distribution and revocation contracts."""
import base64
import json
import os
import time
import unittest
from unittest.mock import patch

import test_maintainers
from agpm import access


class Sharing(unittest.TestCase):
    setUp = test_maintainers.Maintainers.setUp
    member = test_maintainers.Maintainers.member
    device = test_maintainers.Maintainers.device
    root = "/api/t/team"
    p = root + "/plugins/story"
    v = root + "/releases/story/1.0.0"
    other_team = "/api/t/beta"

    def create(self, scope="restricted", version="1.0.0", name="story", **fields):
        meta = dict(name=name, type="role", schemaVersion=1, title="Story", description="Sample", version=version)
        if fields.setdefault("intent", "create") == "create":
            fields["scope"] = scope
        return self.owner.post(
            self.root + "/v2/releases",
            data=dict(manifest=json.dumps(meta), publish_now="true", document="Body", release_notes="说明 " + version, **fields),
        )

    def revision(self):
        return self.owner.get(self.p + "/access").raise_for_status().json()["revision"]

    def link(self, **extra):
        return (
            self.owner.post(self.p + "/links", json=dict(revision=self.revision(), **extra))
            .raise_for_status()
            .json()
        )

    def target(self):
        request = self.other.post(
            "/api/team-requests", json=dict(requested_slug="beta", label="Beta", purpose="test")
        ).json()
        endpoint = f"/api/admin/team-requests/{request['id']}/decision"
        self.admin.post(endpoint, json=dict(decision="approve")).raise_for_status()
        self.assertEqual(self.admin.post(endpoint, json=dict(decision="approve")).status_code, 409)
        self.assertEqual(self.other.post(self.other_team + "/leave").status_code, 409)
        self.other.put(
            self.other_team + "/settings",
            json=dict(revision=1, allow_join_requests=False, accept_invitations=True),
        ).raise_for_status()
        self.assertEqual(self.dev.get("/api/teams").json(), [])

    def test_team_form_errors_and_first_admin(self):
        path = "/api/admin/tenants"
        for value in ("DataAnalys", "-a", "a--b", "a-", "a" * 51):
            for response in (
                self.admin.post(path, json=dict(id=value, label="数据分析师", admin="other")),
                self.other.post("/api/team-requests", json=dict(requested_slug=value, label="数据分析师", purpose="分析")),
            ):
                self.assertEqual(response.status_code, 422)
                self.assertRegex(response.json()["detail"], "团队标识.*50.*小写.*data-analys")
        team = dict(id="data-analys", label="数据分析师")
        for extra in ({}, {"admin": "  "}, {"admin": "unknown"}):
            response = self.admin.post(path, json={**team, **extra})
            self.assertEqual(response.status_code, 422)
            self.assertRegex(response.json()["detail"], "首位管理员.*已登录")
        self.assertEqual(self.other.get("/api/me/team-requests").json(), [])
        self.assertEqual([t["id"] for t in self.admin.get(path).json()], ["team"])
        self.admin.post(path, json=dict(team, admin="other")).raise_for_status()
        self.assertEqual(self.other.get("/api/me").json()["tenants"], [dict(team, role="admin")])

    def test_input_errors_name_the_field(self):
        settings = self.root + "/settings"
        before = self.admin.get(settings).json()
        response = self.admin.put(settings, json=dict(before, description="中" * 501,
            allow_join_requests=True, accept_invitations=True))
        self.assertEqual(response.status_code, 422)
        self.assertIn("团队简介最多 500", response.json()["detail"])
        self.assertEqual(self.admin.get(settings).json(), before)
        response = self.admin.post("/api/device/approve", json=dict(code="1234567G", action="inspect"))
        self.assertEqual(response.status_code, 422)
        self.assertRegex(response.json()["detail"], "设备码.*8.*A-F")
        for fields, hint in (
            (dict(repository="https://github.com/org/.repo"), "2 至 8 段"),
            (dict(repository="https://github.com/org/repo", ref="bad..ref"), "feature/v2"),
        ):
            response = self.admin.post(self.root + "/preview", data=fields)
            self.assertEqual(response.status_code, 422)
            self.assertIn(hint, response.json()["detail"])

    def test_publication_boundaries(self):
        self.create("platform").raise_for_status()
        self.assertEqual(self.create(version="1.1.0").status_code, 409)
        self.assertEqual(self.other.get("/api/catalog").json()[0]["tenant"], "team")
        self.assertEqual(self.other.get("/api/me").json()["tenants"], [])
        data = self.other.get(self.v).json()
        self.server.signing_key.public_key().verify(
            base64.b64decode(data["signature"]), data["descriptor"].encode()
        )
        self.assertEqual(json.loads(data["descriptor"])["source"], {"kind": "shared"})
        self.assertEqual(json.loads(data["descriptor"])["releaseNotes"], "说明 1.0.0")
        rev = self.revision()
        self.owner.put(self.p + "/access", json=dict(scope="restricted", revision=rev)).raise_for_status()
        self.assertEqual(self.create(version="1.1.0", intent="update", revision=rev).status_code, 409)
        self.assertEqual(self.other.get("/api/catalog").json(), [])
        self.assertEqual(self.dev.get(self.root + "/plugins?brief=true").json(), [])
        for url in (
            self.v,
            self.v + "/artifact",
            self.v + "/document",
            self.v + "/document?review=true",
            self.v + "/review-artifact",
            self.p + "/latest",
            self.p + "/comments",
        ):
            self.assertEqual(self.dev.get(url).status_code, 404, url)
        self.admin.get(self.v + "/review-artifact").raise_for_status()
        self.assertEqual(self.admin.get(self.v).status_code, 404)
        with self.server.database(write=True) as db:
            access.backfill(db)
            self.assertEqual(access.policy(db, "team", "story")["scope"], "restricted")
            db.execute("DELETE FROM plugin_access")
            access.backfill(db)
        self.assertEqual(self.owner.get(self.v + "/artifact").status_code, 404)

    def test_visible_catalog_and_managed_subset(self):
        self.create("platform", name="public").raise_for_status()
        self.create("team", name="internal").raise_for_status()
        self.create().raise_for_status()
        self.create(name="private").raise_for_status()
        self.create(version="1.10.0", intent="update", revision=self.revision()).raise_for_status()
        visible = "/api/catalog?visible=true"

        def names(client, path=visible):
            return [i["manifest"]["name"] for i in client.get(path).raise_for_status().json()]

        self.assertEqual(names(self.dev, "/api/catalog"), ["public"])
        self.assertEqual(names(self.dev), ["internal", "public"])
        self.assertEqual(names(self.admin), ["internal", "public"])
        self.assertEqual(names(self.other), ["public"])
        self.assertEqual(names(self.owner), ["internal", "private", "public", "story"])
        self.assertEqual(names(self.owner, "/api/me/resources"), names(self.owner))
        self.owner.put(self.p + "/maintainers", json=dict(username="dev", action="add")).raise_for_status()
        token = dict(token=self.link()["token"])
        for client in (self.other, self.dev):
            client.post("/api/share/claim", json=token).raise_for_status()
            self.assertEqual(client.get(self.v).json()["versions"], ["1.10.0", "1.0.0"])
        self.assertEqual(names(self.dev), ["internal", "public", "story"])
        self.assertEqual(names(self.dev, "/api/me/resources"), ["story"])
        self.assertEqual(names(self.other), ["public", "story"])
        self.assertEqual(names(self.other, "/api/me/resources"), [])
        self.assertEqual(names(self.dev, visible + "&q=team/story&kind=role"), ["story"])
        self.assertEqual(names(self.dev, visible + "&offset=1&limit=1"), ["public"])
        self.owner.put(self.p + "/access", json=dict(scope="restricted", revision=self.revision(),
                                                   revoke_all=True)).raise_for_status()
        self.assertEqual(names(self.other), ["public"])
        self.assertEqual(names(self.dev), ["internal", "public", "story"])
        self.admin.put(self.p + "/visibility", json=dict(hidden=True, note="pause")).raise_for_status()
        self.assertEqual(names(self.other), ["public"])
        self.assertEqual(self.dev.get(visible + "&q=team/story").json()[0]["versions"], [])
        self.assertEqual(self.dev.get(self.v).status_code, 404)

    def test_resource_tags_survive_versions_and_require_current_owner(self):
        self.create(intent="create", scope="team", tags=[" 大数据 ", "SQL", "sql"]).raise_for_status()
        entry = self.owner.get(self.v).json()
        self.assertEqual(entry["tags"], ["大数据", "SQL"])
        edit = self.p + "/tags"
        change = dict(tags=["测试", "QA"], revision=entry["revision"])
        for client in (self.dev, self.admin, self.other, self.device(self.owner)):
            self.assertEqual(client.put(edit, json=change).status_code, 403)
        for bad in (None, "SQL", [False], [""], ["a、b"], ["a\nb"], ["x" * 33], ["x"] * 11):
            self.assertEqual(self.owner.put(edit, json=dict(change, tags=bad)).status_code, 422)
        self.owner.put(edit, json=change).raise_for_status()
        self.assertEqual(self.owner.put(edit, json=change).status_code, 409)
        rev = self.revision()
        self.assertEqual(self.create(version="2.0.0", intent="update", revision=rev,
                                     tags=["x" * 33]).status_code, 422)
        self.assertEqual(self.owner.get(self.p + "/latest").json()["version"], "1.0.0")
        self.create(version="2.0.0", intent="update", revision=rev).raise_for_status()
        old = self.dev.get(self.v).json()
        self.assertEqual(old["signature"], entry["signature"])
        self.assertEqual(old["tags"], change["tags"])
        self.owner.put(self.p + "/maintainers", json=dict(username="dev", action="add")).raise_for_status()
        rev = self.revision()
        self.assertEqual(self.dev.put(edit, json=dict(change, revision=rev)).status_code, 403)
        meta = dict(json.loads(old["descriptor"])["manifest"], version="3.0.0")
        fields = dict(manifest=json.dumps(meta), document="draft", intent="update", base_version="2.0.0",
                      release_notes="draft", revision=rev, tags=["协作者"])
        self.assertEqual(self.dev.post(self.root + "/v2/releases", data=fields).status_code, 403)
        self.owner.put(edit, json=dict(tags=[], revision=rev)).raise_for_status()
        self.assertEqual(self.dev.get(self.v).json()["tags"], [])

    def test_publish_can_explicitly_clear_only_on_owner_update(self):
        self.create("team", tags=["大数据", "测试"]).raise_for_status()
        rev = self.revision()
        change = dict(intent="update", revision=rev, version="1.1.0", clear_tags="true")
        self.assertEqual(self.create(name="another", clear_tags="true").status_code, 422)
        self.assertEqual(self.create(**change, tags=["冲突"]).status_code, 422)
        self.assertEqual(self.create(**dict(change, version="1.0.0")).status_code, 409)
        self.assertEqual(self.revision(), rev)
        self.assertEqual(self.dev.get(self.v).json()["tags"], ["大数据", "测试"])

        self.owner.put(self.p + "/maintainers", json=dict(username="dev", action="add")).raise_for_status()
        change["base_version"] = "1.0.0"
        self.assertEqual(self.create(**change).status_code, 409)
        change["revision"] = self.revision()
        meta = dict(json.loads(self.owner.get(self.v).json()["descriptor"])["manifest"], version="1.1.0")
        data = dict(change, manifest=json.dumps(meta), release_notes="更新")
        blob = self.owner.get(self.v + "/artifact").raise_for_status().content
        device = self.device(self.owner)
        reply = device.post(self.root + "/v2/push", data=data, files={"bundle": ("src.zip", blob)})
        self.assertEqual(reply.status_code, 422)
        self.assertIn("仅网页更新", reply.json()["detail"])
        self.assertFalse(self.dev.get(self.p + "/publication-context").json()["direct"])
        self.assertEqual(self.dev.post(self.root + "/v2/releases", data=dict(data, document="draft")).status_code, 403)
        self.assertEqual(self.dev.get(self.v).json()["tags"], ["大数据", "测试"])
        self.create(**change).raise_for_status()
        self.assertEqual(self.dev.get(self.v).json()["tags"], [])
        self.assertEqual(self.dev.get("/api/catalog?visible=true&brief=true&tag=测试").json(), [])
        self.assertEqual(self.dev.get(self.p + "/latest").json()["version"], "1.1.0")

    def test_preview_supplies_only_owners_current_resource_tags(self):
        self.create(tags=["大数据", "测试"]).raise_for_status()
        blob = self.owner.get(self.v + "/artifact").raise_for_status().content

        def preview(client):
            reply = client.post(self.root + "/preview", files={"bundle": ("src.zip", blob)})
            return reply.raise_for_status().json()["choices"][0]

        choice = preview(self.owner)
        self.assertEqual(choice["tags"], ["大数据", "测试"])
        self.assertEqual(choice["revision"], self.revision())
        self.assertNotIn("tags", preview(self.peer))
        self.owner.put(self.p + "/maintainers", json=dict(username="dev", action="add")).raise_for_status()
        self.assertNotIn("tags", preview(self.dev))

    def test_catalog_tag_search_before_pagination(self):
        self.create(intent="create", scope="platform", tags=["测试", "SQL"]).raise_for_status()
        self.create(name="alpha", intent="create", scope="team", tags=["测试"]).raise_for_status()
        self.create(name="beta", intent="create", scope="restricted", tags=["秘密"]).raise_for_status()
        self.create(version="1.10.0", intent="update", revision=self.revision()).raise_for_status()

        def search(client, **params):
            return client.get("/api/catalog", params=dict(visible=True, brief=True, **params)).raise_for_status().json()

        rows = search(self.dev, tag=["测试", "sql"], kind="role", source="team", q="STORY", limit=1)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["manifest"]["version"], "1.10.0")
        self.assertEqual(set(rows[0]), {"tenant", "tags", "manifest"})
        self.assertEqual(search(self.dev, tag="测试", offset=1, limit=1), rows)
        self.assertEqual(search(self.other, q="sq"), rows)
        self.assertEqual(search(self.other, tag="测"), [])
        self.assertEqual(search(self.dev, kind="skill"), [])
        self.assertEqual(search(self.dev, source="other"), [])
        self.assertEqual(search(self.dev, q="秘密"), [])
        self.assertEqual(search(self.admin, tag="秘密"), [])
        self.assertEqual(len(self.owner.get("/api/me/resources?tag=测试").json()), 2)
        self.assertEqual(len(self.dev.get("/api/catalog?visible=true&tag=测试").json()), 2)
        self.assertEqual(len(self.dev.get("/api/catalog?tag=测试").json()), 1)
        self.admin.put(self.p + "/visibility", json=dict(hidden=True, note="pause")).raise_for_status()
        self.assertEqual(search(self.owner, tag="sql"), [])
        self.assertEqual(search(self.other, tag="sql"), [])
        self.assertEqual(self.owner.put(self.p + "/tags", json=dict(tags=[], revision=self.revision())).status_code, 409)

    def test_publication_targets_and_atomic_invites(self):
        self.target()
        self.admin.post("/api/admin/tenants", json=dict(id="gamma", label="Gamma", admin="peer")).raise_for_status()
        search = self.root + "/share-targets"
        self.assertEqual(self.dev.get(search).status_code, 404)
        self.assertEqual(self.other.get(search).status_code, 404)
        self.assertEqual(self.device(self.owner).get(search).status_code, 403)
        self.assertEqual([r["id"] for r in self.admin.get(search).json()], ["beta"])
        self.assertEqual(self.owner.get(search + "?q=ETA&limit=1").json(),
                         [dict(id="beta", label="Beta", uncovered=0, uncovered_refs=[], invitable_names=[])])
        inbox = self.other_team + "/share-inbox"
        for targets in (["beta", "gamma"], ["team"], [f"t{i}" for i in range(51)]):
            self.assertEqual(self.create(target_ids=targets).status_code, 422)
        self.assertEqual(self.create("platform", target_ids=["beta"]).status_code, 409)
        with patch.dict(os.environ, AGPM_SHARING="0"):
            self.assertEqual(self.create(target_ids=["beta"]).status_code, 409)
        self.assertEqual(self.other.get(inbox).json(), [])
        with self.server.database() as db:
            for table in ("plugin_owners", "plugin_access", "releases", "release_team_grants"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)
        self.peer.put("/api/t/gamma/settings", json=dict(revision=1, allow_join_requests=False,
                                                        accept_invitations=True)).raise_for_status()
        self.assertEqual(self.owner.get(search + "?offset=1&limit=1").json()[0]["id"], "gamma")
        self.create("team", target_ids=["beta", "gamma", "beta"]).raise_for_status()
        self.dev.get(self.v).raise_for_status()
        self.assertEqual(self.other.get(self.v).status_code, 404)
        for admin, name in ((self.other, "beta"), (self.peer, "gamma")):
            invitation, = admin.get(f"/api/t/{name}/share-inbox").json()
            self.assertEqual(invitation["status"], "pending")
        response = self.create(intent="update", version="1.1.0", revision=self.revision(), target_ids=["beta"])
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.owner.get(self.p + "/latest").json()["version"], "1.0.0")

    def test_audience_atomic_scope_grants_and_links(self):
        self.target()
        self.create("platform").raise_for_status()
        path = self.p + "/audience"
        change = dict(scope="restricted", revision=self.revision(), target_ids=["beta"])
        result = self.owner.put(path, json=change).raise_for_status().json()
        self.assertEqual(result, dict(scope="restricted", revision=self.revision(), created=["beta"]))
        self.assertEqual(self.owner.put(path, json=change).status_code, 409)
        self.assertEqual(self.dev.get(self.v).status_code, 404)
        self.assertEqual(self.other.get(self.v).status_code, 404)
        inbox = self.other_team + "/share-inbox"
        grant, = self.other.get(inbox).json()
        self.other.post(f"{inbox}/{grant['id']}/decision", json=dict(decision="accept", scope="resource")).raise_for_status()
        link = self.link()
        self.other.post("/api/share/claim", json=dict(token=link["token"])).raise_for_status()
        self.owner.put(path, json=dict(scope="team", revision=self.revision())).raise_for_status()
        self.assertEqual(set(self.other.get(self.v).json()["paths"]), {"grant:beta", "link"})
        self.dev.get(self.v).raise_for_status()
        self.create(name="another").raise_for_status()
        another = self.owner.post(self.root + "/plugins/another/links", json=dict(revision=1)).json()
        revoke = dict(scope="restricted", revision=self.revision(), grant_ids=[grant["id"]], link_ids=[link["id"]])
        for edits, status in ((dict(target_ids=["missing"]), 422), (dict(link_ids=[another["id"]]), 409),
                              (dict(grant_ids=[grant["id"], 999]), 409), (dict(grant_ids=[True]), 422),
                              (dict(target_ids="beta"), 422)):
            self.assertEqual(self.owner.put(path, json={**revoke, **edits}).status_code, status)
            self.assertEqual(self.revision(), revoke["revision"])
            self.assertEqual(set(self.other.get(self.v).json()["paths"]), {"grant:beta", "link"})
            self.dev.get(self.v).raise_for_status()
        result = self.owner.put(path, json=revoke).raise_for_status().json()
        self.assertEqual(result["revision"], self.revision())
        self.assertEqual(self.other.get(self.v).status_code, 404)
        self.assertEqual(self.dev.get(self.v).status_code, 404)
        self.other.post("/api/share/claim", json=dict(token=another["token"])).raise_for_status()
        with self.server.database() as db:
            audit = [r[0] for r in db.execute("SELECT action FROM audit WHERE tenant='team' AND actor='owner'")]
            for action in ("grant:revoked", "grant:invite", "revoke_link"):
                self.assertEqual(audit.count(action), 1)

    def test_audience_is_web_owner_only_and_respects_suspension(self):
        self.target()
        self.create().raise_for_status()
        self.owner.put(self.p + "/maintainers", json=dict(username="dev", action="add")).raise_for_status()
        path = self.p + "/audience"
        change = dict(scope="team", revision=self.revision(), target_ids=["beta"])
        device = self.device(self.owner)
        with self.server.database(write=True) as db:
            device.headers["Authorization"] = "Bearer " + self.server.issue(db, "owner", "cli-release-access")
        for client in (self.admin, self.dev, self.other, device):
            self.assertEqual(client.put(path, json=change).status_code, 403)
        fields = dict(intent="create", scope="team", target_ids=["beta"], manifest=json.dumps(
            dict(name="cli", type="role", schemaVersion=1, title="CLI", description="Sample", version="1.0.0")))
        blob = self.server.document_bundle(json.loads(fields["manifest"]), "Body")
        self.assertEqual(device.post(self.root + "/v2/push", data=fields, files={"bundle": ("demo.zip", blob)}).status_code, 422)
        self.assertEqual(self.owner.put(path, json=dict(change, scope="platform")).status_code, 409)
        with patch.dict(os.environ, AGPM_SHARING="0"):
            self.assertEqual(self.owner.put(path, json=dict(change, target_ids=[])).status_code, 409)
            self.assertEqual(self.owner.put(path, json=dict(change, scope="restricted")).status_code, 409)
        self.assertEqual(self.revision(), change["revision"])
        self.admin.put(self.p + "/visibility", json=dict(hidden=True, note="pause")).raise_for_status()
        change["revision"] = self.revision()
        self.assertEqual(self.owner.put(path, json=dict(change, target_ids=[])).status_code, 409)
        self.assertEqual(self.owner.put(path, json=dict(change, scope="restricted")).status_code, 409)
        self.assertEqual(self.other.get(self.other_team + "/share-inbox").json(), [])

    def test_personal_shares_are_read_only_and_independently_revocable(self):
        self.target()
        for users in (["owner"], ["other", "missing"], ["other", "  "]):
            self.assertEqual(self.create(user_ids=users, target_ids=["beta"]).status_code, 422)
        self.assertEqual(self.other.get(self.other_team + "/share-inbox").json(), [])
        self.create(user_ids=["other", "dev", "other"]).raise_for_status()
        state = self.owner.get(self.p + "/access").json()
        self.assertEqual(state["sharingState"]["users"], ["dev", "other"])
        self.assertEqual(self.other.get(self.v).json()["paths"], ["personal"])
        self.assertEqual(self.other.get("/api/me/resources").json(), [])
        self.assertEqual(self.other.get(self.p + "/access").status_code, 403)
        self.assertEqual(self.other.get(self.v + "/review-artifact").status_code, 404)
        self.assertEqual(self.other.get(self.v + "/document").json()["text"], "Body")
        self.assertTrue(self.owner.get(self.p + "/publication-context").json()["has_shares"])
        rev = self.revision()
        self.create(intent="update", version="1.1.0", revision=rev).raise_for_status()
        self.assertEqual(self.other.get(self.p + "/latest").json()["version"], "1.1.0")
        path = self.p + "/audience"
        edit = dict(scope="restricted", revision=self.revision(), revoke_users=["dev"], user_ids=["peer"])
        self.assertEqual(self.owner.put(path, json=dict(edit, user_ids=["owner"])).status_code, 422)
        self.assertEqual(self.owner.put(path, json=dict(edit, revision=rev)).status_code, 409)
        self.assertEqual(self.owner.put(path, json=dict(edit, revoke_users=["missing"])).status_code, 409)
        self.dev.get(self.v).raise_for_status()
        self.owner.put(path, json=edit).raise_for_status()
        self.assertEqual(self.dev.get(self.v).status_code, 404)
        self.assertEqual(self.peer.get(self.v).json()["paths"], ["personal"])
        with patch.dict(os.environ, AGPM_SHARING="0"):
            self.assertEqual(self.other.get(self.v).status_code, 404)
            self.assertEqual(self.owner.put(path, json=dict(scope="restricted", revision=self.revision(),
                                                           user_ids=["dev"])).status_code, 409)
        rev = self.revision()
        status = "/api/admin/users/other/status"
        self.admin.put(status, json=dict(disabled=True, reason="test")).raise_for_status()
        self.assertGreater(self.revision(), rev)
        self.assertEqual(self.owner.put(path, json=dict(scope="restricted", revision=self.revision(),
                                                       user_ids=["other"])).status_code, 422)
        self.admin.put(status, json=dict(disabled=False, reason="test")).raise_for_status()
        self.other.post("/api/login", json=dict(username="other", password="local-other")).raise_for_status()
        self.assertEqual(self.other.get(self.v).status_code, 404)
        visibility = self.p + "/visibility"
        for hidden in (True, False):
            self.admin.put(visibility, json=dict(hidden=hidden, revision=self.revision(), note="test")).raise_for_status()
        self.assertEqual(self.peer.get(self.v).status_code, 404)

    def test_legacy_scope_changes_preserve_personal_shares(self):
        self.create(user_ids=["other"]).raise_for_status()
        path = self.p + "/access"
        self.owner.put(path, json=dict(scope="team", revision=self.revision())).raise_for_status()
        self.other.get(self.v).raise_for_status()
        body = dict(scope="restricted", revision=self.revision(), revoke_all=True)
        self.assertEqual(self.owner.put(path, json=body).status_code, 409)
        self.other.get(self.v).raise_for_status()
        self.owner.put(path, json=dict(body, confirm_personal=True)).raise_for_status()
        self.assertEqual(self.other.get(self.v).status_code, 404)

    def test_team_label_search_only_returns_visible_resources(self):
        self.admin.put(self.root + "/settings", json=dict(revision=1, label="数据工程部",
                      allow_join_requests=False, accept_invitations=False)).raise_for_status()
        self.create("team").raise_for_status()
        self.create("restricted", name="hidden").raise_for_status()
        url = "/api/catalog?visible=true&q=数据工程"
        row, = self.dev.get(url).json()
        self.assertEqual((row["sourceLabel"], row["manifest"]["name"]), ("数据工程部", "story"))
        self.assertEqual(len(self.dev.get(url + "&brief=true").json()), 1)
        self.assertEqual(self.other.get(url).json(), [])

    def test_reference_invites_require_explicit_owned_direct_references(self):
        self.target()
        self.create().raise_for_status()
        self.create(name="another").raise_for_status()
        parent = dict(name="parent", type="workflow", version="1.0.0", title="Parent",
                      description="Sample", schemaVersion=1, references=["story@1.0.0"])
        self.owner.post(self.root + "/v2/releases", data=dict(manifest=json.dumps(parent), publish_now="true",
                        document="text", intent="create", scope="restricted")).raise_for_status()
        path = self.root + "/plugins/parent"
        self.assertEqual(self.owner.get(path + "/share-targets").json()[0]["invitable_names"], ["story"])
        edit = dict(scope="team", revision=1, target_ids=["beta"], reference_names=["another"])
        self.assertEqual(self.owner.put(path + "/audience", json=edit).status_code, 422)
        inbox = self.other_team + "/share-inbox"
        self.assertEqual(self.other.get(inbox).json(), [])
        self.owner.put(path + "/audience", json=dict(edit, reference_names=["story"])).raise_for_status()
        self.assertEqual({r["name"] for r in self.other.get(inbox).json()}, {"parent", "story"})
        self.assertGreater(self.revision(), 1)
        self.assertEqual(self.other.get(self.v).status_code, 404)
        self.assertEqual(self.owner.get(path + "/share-targets").json()[0]["invitable_names"], [])
        self.owner.put(self.p + "/owner", json=dict(username="peer", revision=self.revision())).raise_for_status()
        self.assertEqual(self.owner.get(path + "/share-targets").json()[0]["uncovered_refs"], [])
        state = self.owner.get(path + "/access").json()
        edit.update(revision=state["revision"], reference_names=["story"])
        self.assertEqual(self.owner.put(path + "/audience", json=edit).status_code, 422)

    def test_team_scope_and_two_external_invitations(self):
        self.target()
        def team(name, admin):
            self.admin.post("/api/admin/tenants", json=dict(id=name, label=name, admin=admin)).raise_for_status()
        team("mine", "owner")
        team("gamma", "peer")
        self.owner.put("/api/t/mine/members", json=dict(username="other", role="member")).raise_for_status()
        self.peer.put("/api/t/gamma/members", json=dict(username="other", role="member")).raise_for_status()
        self.peer.put("/api/t/gamma/settings", json=dict(revision=1, allow_join_requests=False,
                                                          accept_invitations=True)).raise_for_status()
        self.create(intent="create", scope="team", tags=["测试"]).raise_for_status()
        path = "/api/catalog?visible=true&brief=true&tag=测试"
        self.assertEqual(len(self.dev.get(path).json()), 1)
        self.assertEqual(self.other.get(path).json(), [])
        batch = self.p + "/team-grants/batch"
        self.owner.post(batch, json=dict(action="invite", revision=self.revision(),
                                         target_ids=["beta", "gamma"])).raise_for_status()
        self.assertEqual(self.other.get(path).json(), [])
        self.assertEqual(self.other.get(self.v).status_code, 404)
        for team_id, admin in (("beta", self.other), ("gamma", self.peer)):
            inbox = f"/api/t/{team_id}/share-inbox"
            invitation = admin.get(inbox).json()[0]
            admin.post(f"{inbox}/{invitation['id']}/decision",
                       json=dict(decision="accept", scope="resource")).raise_for_status()
            self.assertEqual(len(self.other.get(path).json()), 1)
        self.assertEqual(self.other.get(self.v).json()["paths"], ["grant:beta", "grant:gamma"])
        for expected in (1, 0):
            grants = self.owner.get(self.p + "/access").json()["sharingState"]["grants"]
            self.owner.post(batch, json=dict(action="revoke", revision=self.revision(),
                                             grant_ids=[grants[0]["id"]])).raise_for_status()
            self.assertEqual(len(self.other.get(path).json()), expected)
        self.assertEqual(self.other.get(self.v + "/artifact").status_code, 404)

    def test_same_name_resources_and_private_popularity(self):
        self.create("platform").raise_for_status()
        self.create("team", name="alpha").raise_for_status()
        self.target()
        meta = dict(name="story", type="role", schemaVersion=1, title="Other", description="Sample", version="1.0.0")
        self.other.post(self.other_team + "/v2/releases", data=dict(
            manifest=json.dumps(meta), publish_now="true", document="Body", intent="create", scope="platform"
        )).raise_for_status()
        self.dev.post(self.p + "/comments", json=dict(body="internal")).raise_for_status()
        with self.server.database(write=True) as db:
            db.execute("INSERT INTO events VALUES ('team','dev','event','story','1.0.0','codex','installed','',?)",
                       (time.time(),))
        path = "/api/catalog?visible=true&order=popular"
        rows = self.dev.get(path).raise_for_status().json()
        self.assertEqual([(r["tenant"], r["manifest"]["name"]) for r in rows],
                         [("team", "story"), ("team", "alpha"), ("beta", "story")])
        self.assertEqual((rows[0]["installs30d"], rows[0]["comments"]), (1, 1))
        external = self.other.get(path).raise_for_status().json()
        self.assertEqual([r["tenant"] for r in external], ["beta", "team"])
        self.assertNotIn("comments", external[1])
        self.assertNotIn("installs30d", external[1])
        self.assertEqual([r["tenant"] for r in self.owner.get("/api/me/resources?q=/story").json()], ["team"])

    def test_link_resume_reset_expiry_and_tamper(self):
        self.create().raise_for_status()
        link = self.link()
        token = dict(token=link["token"])
        self.other.post("/api/share/resume", json=token).raise_for_status()
        self.other.post("/api/share/preview", json={}).raise_for_status()
        self.assertEqual(self.other.get(self.v).status_code, 404)
        self.other.post("/api/share/claim", json={}).raise_for_status()
        self.assertEqual(self.other.post("/api/share/claim", json={}).status_code, 404)
        self.other.post("/api/share/claim", json=token).raise_for_status()
        self.assertEqual(self.owner.get(self.p + "/access").json()["sharingState"]["links"][0]["claims"], 1)
        self.create(version="1.1.0", intent="update", revision=self.revision()).raise_for_status()
        self.assertEqual(self.other.get(self.v).json()["current_version"], "1.1.0")
        self.assertEqual(self.other.get(self.p + "/latest").json()["version"], "1.1.0")
        self.assertEqual(self.other.get(self.v + "/document").json()["text"], "Body")
        self.other.get(self.v.replace("1.0.0", "1.1.0")).raise_for_status()
        self.assertEqual(self.other.post("/api/share/preview", json=token).json()["version"], "1.1.0")
        new = self.link(replace_ids=[link["id"]])
        self.assertEqual(self.other.post("/api/share/claim", json=token).status_code, 404)
        self.assertEqual(self.other.get(self.v + "/artifact").status_code, 404)
        self.other.post("/api/share/claim", json=dict(token=new["token"])).raise_for_status()
        with patch.dict(os.environ, AGPM_SHARING="0"):
            self.assertEqual(self.other.get(self.v).status_code, 404)
        with self.server.database(write=True) as db:
            db.execute("UPDATE release_links SET expires_at=?", (time.time() - 1,))
        self.assertEqual(self.other.get("/api/me/claimed-resources").json(), [])
        with self.server.database(write=True) as db:
            db.execute("UPDATE releases SET signature='invalid'")
        self.assertEqual(self.owner.get(self.v + "/artifact").status_code, 409)

    def test_expiry_is_not_cancellation(self):
        self.create().raise_for_status()
        self.target()
        self.owner.post(self.p + "/team-grants/batch", json=dict(
            action="invite", revision=self.revision(), target_ids=["beta"])).raise_for_status()
        rev = self.revision()
        with self.server.database(write=True) as db:
            db.execute("UPDATE release_team_grants SET expires_at=1")
            access.close_grants(db, "consumer_tenant=?", ("beta",), "other")
            self.assertEqual(db.execute("SELECT status FROM release_team_grants").fetchone()[0], "expired")
        self.assertEqual(self.revision(), rev)

    def test_grants_and_membership(self):
        self.create().raise_for_status()
        self.target()
        self.assertEqual(self.owner.get(self.p + "/share-targets").json()[0]["id"], "beta")
        rev = self.revision()
        url = self.p + "/team-grants/batch"
        self.assertEqual(
            self.owner.post(
                url, json=dict(action="invite", revision=rev, target_ids=["beta", "missing"])
            ).status_code,
            422,
        )
        inbox = self.other_team + "/share-inbox"
        self.assertEqual(self.other.get(inbox).json(), [])
        self.owner.post(
            url, json=dict(action="invite", revision=rev, target_ids=["beta", "beta"])
        ).raise_for_status()
        self.assertEqual(self.other.get(self.v).status_code, 404)
        with patch.dict(os.environ, AGPM_SHARING="0"):
            item = self.other.get(inbox).raise_for_status().json()[0]
            self.assertIsNone(item["version"])
            self.assertIsNone(item["sha256"])
            self.assertIsNone(item["permissions"])
            self.assertEqual(item["title"], "story")
            self.assertTrue(item["paused"])
        invitation = self.other.get(inbox).raise_for_status().json()[0]
        accept = inbox + "/" + str(invitation["id"]) + "/decision"
        self.assertEqual(self.other.post(accept, json=dict(decision="accept")).status_code, 409)
        self.other.post(accept, json=dict(decision="accept", scope="resource")).raise_for_status()
        self.create(version="1.1.0", intent="update", revision=self.revision()).raise_for_status()
        self.other.get(self.v.replace("1.0.0", "1.1.0") + "/artifact").raise_for_status()
        self.assertEqual(self.other.get("/api/me/shared-resources").json()[0]["versions"], ["1.1.0", "1.0.0"])
        self.assertEqual(self.other.get("/api/catalog?visible=true").json()[0]["versions"], ["1.1.0", "1.0.0"])
        self.other.put(
            self.other_team + "/settings",
            json=dict(revision=2, allow_join_requests=True, accept_invitations=False),
        ).raise_for_status()
        join = self.other_team + "/join-requests"
        application = self.dev.post(join, json=dict(reason="test")).raise_for_status().json()
        self.assertEqual(self.dev.get(self.v).status_code, 404)
        self.other.post(
            join + "/" + str(application["id"]) + "/decision", json=dict(decision="approve")
        ).raise_for_status()
        self.dev.get(self.v + "/artifact").raise_for_status()
        token = dict(token=self.link()["token"])
        self.dev.post("/api/share/claim", json=token).raise_for_status()
        self.assertEqual(len(self.dev.get("/api/catalog?visible=true").json()), 1)
        self.dev.post(self.other_team + "/leave").raise_for_status()
        self.assertEqual(self.dev.get(self.v).json()["paths"], ["link"])
        self.owner.put(
            self.p + "/access", json=dict(scope="restricted", revision=self.revision(), revoke_all=True)
        ).raise_for_status()
        for client in (self.dev, self.other):
            self.assertEqual(client.get(self.v + "/artifact").status_code, 404)
        self.assertEqual(self.other.post(accept, json=dict(decision="accept")).status_code, 409)

    def test_legacy_links_and_grants_cover_resource(self):
        self.create().raise_for_status()
        self.target()
        link = self.link()
        self.other.post("/api/share/claim", json=dict(token=link["token"])).raise_for_status()
        self.create(version="1.1.0", intent="update", revision=self.revision()).raise_for_status()
        with self.server.database(write=True) as db:
            # Model old rows for two versions, including a duplicate invitation.
            db.execute("""INSERT INTO release_links VALUES(NULL,'team','story','1.1.0',?,?,NULL,'owner',?)""",
                       (self.server.token_hash("second"), time.time()+600, time.time()))
            for version, status in [("1.0.0", "active"), ("1.1.0", "pending")]:
                db.execute("""INSERT INTO release_team_grants VALUES(
                    NULL,'team','story',?,'beta',?,'owner',?,NULL,NULL,NULL)""", (version,status,time.time()+600))
            access.backfill(db)
            access.backfill(db)
        panel = self.owner.get(self.p + "/access").json()
        self.assertEqual(len(panel["sharingState"]["links"]), 2)
        grants = panel["sharingState"]["grants"]
        self.assertEqual([g["status"] for g in grants], ["active"])
        self.assertEqual(self.owner.post(self.v + "/links", json=dict(revision=self.revision())).status_code, 409)
        self.assertEqual(self.owner.post(self.v + "/team-grants/batch", json={}).status_code, 409)
        self.dev.post("/api/share/claim", json=dict(token="second")).raise_for_status()
        self.dev.get(self.v + "/artifact").raise_for_status()
        row = next(r for r in self.owner.get(self.root+"/reviews").json() if r["version"]=="1.0.0")
        self.owner.post(self.v+"/review", json=dict(decision="withdraw",note="old",
                        sha256=row["descriptor"]["sha256"])).raise_for_status()
        current = self.v.replace("1.0.0", "1.1.0")
        self.assertEqual(self.other.get(self.v + "/artifact").status_code, 404)
        self.assertEqual(set(self.other.get(current).json()["paths"]), {"link", "grant:beta"})
        self.owner.post(self.p + f"/links/{link['id']}/revoke", json=dict(revision=self.revision())).raise_for_status()
        self.assertEqual(self.other.get(current).json()["paths"], ["grant:beta"])
        self.owner.post(self.p+"/team-grants/batch", json=dict(action="revoke",grant_ids=[grants[0]["id"]],
                        revision=self.revision())).raise_for_status()
        self.assertEqual(self.other.get(current).status_code, 404)
        self.dev.get(current).raise_for_status()

    def test_disable_sessions(self):
        self.create().raise_for_status()
        token = dict(token=self.link()["token"])
        self.other.post("/api/share/claim", json=token).raise_for_status()
        device = self.device(self.other)
        device.get(self.v).raise_for_status()
        path = "/api/admin/users/other/status"
        for disabled in (True, False):
            self.admin.put(path, json=dict(disabled=disabled, reason="offboarding")).raise_for_status()
            self.assertEqual(self.other.get("/api/me").status_code, 401)
            self.assertEqual(device.get(self.v + "/artifact").status_code, 401)
            login = self.other.post("/api/login", json=dict(username="other", password="local-other"))
            self.assertEqual(login.status_code, 403 if disabled else 200)
        self.assertEqual(self.other.post("/api/share/claim", json=token).status_code, 404)

    def test_logout_invalidates_resume(self):
        self.create().raise_for_status()
        self.other.post("/api/share/resume", json=dict(token=self.link()["token"])).raise_for_status()
        self.dev.cookies.set("share_resume", self.other.cookies["share_resume"])
        self.other.post("/api/logout", json={}).raise_for_status()
        self.assertEqual(self.dev.post("/api/share/claim", json={}).status_code, 404)

    def test_invalid_owner_has_no_review_access(self):
        self.create().raise_for_status()
        with self.server.database(write=True) as db:
            db.execute("UPDATE members SET role='member' WHERE user='owner'")
        self.assertEqual(self.owner.get(self.root + "/reviews").json(), [])
        self.assertEqual(self.owner.get(self.v + "/document?review=true").status_code, 404)

    def test_reference_is_not_a_grant(self):
        self.target()
        self.create().raise_for_status()
        parent = dict(
            name="parent",
            type="workflow",
            version="1.0.0",
            title="Parent",
            description="Sample",
            schemaVersion=1,
            references=["story@1.0.0"],
        )
        data = dict(
            manifest=json.dumps(parent), publish_now="true", document="text", intent="create", scope="platform"
        )
        url = self.root + "/v2/releases"
        self.assertEqual(self.peer.post(url, data=data).status_code, 409)
        self.owner.post(url, data=data).raise_for_status()
        targets = self.root + "/plugins/parent/share-targets"
        self.assertEqual(self.owner.get(targets).json()[0]["uncovered_refs"], ["story@1.0.0"])
        self.assertEqual(self.peer.get(targets).status_code, 403)
        path = self.root + "/releases/parent/1.0.0"
        self.assertEqual(self.other.get(path).json()["references"][0]["status"], "unavailable")
        self.other.post("/api/share/claim", json=dict(token=self.link()["token"])).raise_for_status()
        self.assertEqual(self.other.get(path + "/document").json()["references"][0]["type"], "role")
        self.owner.put(
            self.p + "/access", json=dict(scope="restricted", revision=self.revision(), revoke_all=True)
        ).raise_for_status()
        self.assertEqual(self.other.get(path + "/document").json()["references"][0]["status"], "unavailable")

        with self.server.database(write=True) as db:
            db.execute("UPDATE releases SET status='revoked' WHERE name='story'")
        self.assertEqual(self.owner.get(path).json()["references"][0]["status"], "revoked")
        self.assertEqual(self.other.get(path).json()["references"][0]["status"], "unavailable")
        self.assertEqual(self.owner.get(self.v + "/artifact").status_code, 404)

    def test_hidden_and_stale_changes(self):
        self.create("team").raise_for_status()
        token = dict(token=self.link()["token"])
        self.other.post("/api/share/claim", json=token).raise_for_status()
        rev = self.revision()
        url = self.p + "/visibility"
        self.admin.put(url, json=dict(hidden=True, note="pause", revision=rev)).raise_for_status()
        self.assertEqual(self.other.get(self.v + "/artifact").status_code, 404)
        self.assertEqual(
            self.owner.put(self.p + "/access", json=dict(scope="platform", revision=self.revision())).status_code,
            409,
        )
        self.assertEqual(
            self.admin.put(url, json=dict(hidden=False, note="restore", revision=rev)).status_code, 409
        )
        self.admin.put(url, json=dict(hidden=False, note="restore", revision=self.revision())).raise_for_status()
        self.assertEqual(self.other.post("/api/share/claim", json=token).status_code, 404)
        self.assertEqual(self.other.get(self.v).status_code, 404)
        self.dev.get(self.v).raise_for_status()

    def test_policy_migration_is_one_time(self):
        self.create("team").raise_for_status()
        with self.server.database(write=True) as db:
            db.execute("DELETE FROM settings WHERE key='access-v1'")
            db.execute("DELETE FROM plugin_access")
            access.backfill(db)
            self.assertEqual(access.policy(db, "team", "story")["scope"], "team")
        self.owner.put(
            self.p + "/access", json=dict(scope="platform", revision=self.revision())
        ).raise_for_status()
        meta = dict(
            name="story", type="role", version="1.1.0", title="Story", description="Sample", schemaVersion=1
        )
        data = dict(manifest=json.dumps(meta), publish_now="true", document="text")
        self.assertEqual(self.owner.post(self.root + "/releases", data=data).status_code, 409)
        with self.server.database(write=True) as db:
            access.backfill(db)
            self.assertEqual(access.policy(db, "team", "story")["scope"], "platform")
        with patch.dict(os.environ, AGPM_PLATFORM_READ="0"):
            self.assertEqual(self.other.get(self.v).status_code, 404)
            self.dev.get(self.v).raise_for_status()
