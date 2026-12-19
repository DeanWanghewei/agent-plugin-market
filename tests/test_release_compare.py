"""Published and review comparisons against an isolated market."""
import io
import json
import unittest
import zipfile

import test_maintainers


class ReleaseComparison(unittest.TestCase):
    setUp = test_maintainers.Maintainers.setUp
    member = test_maintainers.Maintainers.member
    create = test_maintainers.Maintainers.create
    grant = test_maintainers.Maintainers.grant
    submit = test_maintainers.Maintainers.submit
    review = test_maintainers.Maintainers.review
    root = "/api/t/team"
    path = root + "/plugins/demo/maintainers"
    compare = root + "/releases/demo/2.0.0/compare?base=1.0.0"

    def test_documents_and_permission_boundaries(self):
        for version, body in (("1.0.0", "开头\n旧行\n"), ("1.1.0", "中间版本"), ("2.0.0", "开头\n<新行>\n")):
            meta = dict(name="demo", type="role", schemaVersion=1, title="角色", description="示例", version=version)
            self.owner.post(self.root + "/releases", data=dict(
                manifest=json.dumps(meta), publish_now="true", document=body, release_notes=version)).raise_for_status()
        self.assertEqual(self.other.get(self.compare).status_code, 404)
        result = self.dev.get(self.compare).raise_for_status().json()
        self.assertEqual(result["before"]["releaseNotes"], "1.0.0")
        self.assertEqual(result["after"]["releaseNotes"], "2.0.0")
        self.assertIn("-旧行\n+<新行>", result["diff"])
        self.assertNotIn("中间版本", result["diff"])
        self.assertNotIn("source", result["before"])
        self.assertEqual(self.dev.get(self.compare.replace("1.0.0", "2.0.0")).status_code, 422)
        self.review("1.0.0", "withdraw").raise_for_status()
        self.assertEqual(self.dev.get(self.compare).status_code, 404)
        self.assertEqual(self.owner.get(self.compare + "&review=true").status_code, 404)

    def test_review_and_archive_integrity(self):
        self.create()
        blob = io.BytesIO()
        with zipfile.ZipFile(blob, "w") as bundle:
            bundle.writestr("SKILL.md", "---\nname: demo\ndescription: Sample\n---\nNew")
            bundle.writestr("bin/start", b"#!/bin/sh\n")
        self.bundle = blob.getvalue()
        self.meta["permissions"] = {"network": ["example.org"]}
        self.submit(self.dev, "2.0.0", "1.0.0").raise_for_status()
        review = self.compare + "&review=true"
        self.assertEqual(self.owner.get(self.compare).status_code, 404)
        self.assertEqual(self.peer.get(review).status_code, 404)
        result = self.owner.get(review).raise_for_status().json()
        self.assertEqual(result["files"]["added"], ["bin/start"])
        self.assertEqual(result["files"]["changed"], ["SKILL.md"])
        self.assertEqual(result["files"]["executableAdded"], ["bin/start"])
        self.assertEqual(result["before"]["permissions"], {})
        self.assertEqual(result["after"]["permissions"], self.meta["permissions"])
        self.review("2.0.0").raise_for_status()
        self.assertEqual(self.owner.get(review).status_code, 409)
        self.assertEqual(self.peer.get(self.compare).json(), result)
        reverse = self.peer.get(self.root + "/releases/demo/1.0.0/compare?base=2.0.0").json()
        self.assertEqual(reverse["files"]["removed"], ["bin/start"])
        with self.server.database(write=True) as db:
            db.execute("UPDATE releases SET artifact=? WHERE version='1.0.0'", (b"invalid",))
        self.assertEqual(self.peer.get(self.compare).status_code, 409)
        with self.server.database(write=True) as db:
            db.execute("UPDATE releases SET signature='' WHERE version='2.0.0'")
        result = self.peer.get(self.compare)
        self.assertEqual(result.status_code, 409)
        self.assertIn("签名", result.json()["detail"])

    def test_large_documents_and_access_changes(self):
        for version in ("1.0.0", "2.0.0"):
            meta = dict(name="demo", type="rule", schemaVersion=1, title="规则", description="示例", version=version)
            self.owner.post(self.root + "/releases", data=dict(
                manifest=json.dumps(meta), publish_now="true", document=version + "\n" * 5000 + "尾行",
                release_notes=version)).raise_for_status()
        result = self.dev.get(self.compare).raise_for_status().json()
        self.assertNotIn("diff", result)
        self.assertEqual(result["texts"], [v + "\n" * 5000 + "尾行" for v in ("1.0.0", "2.0.0")])
        access = self.root + "/plugins/demo/access"
        revision = self.owner.get(access).json()["revision"]
        self.owner.put(access, json=dict(revision=revision, scope="restricted")).raise_for_status()
        self.assertEqual(self.dev.get(self.compare).status_code, 404)
        self.assertEqual(self.owner.get(self.compare).status_code, 200)
