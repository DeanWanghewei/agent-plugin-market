"""DSH package contracts across static import, signing and distribution."""
import base64
from copy import deepcopy
import json
import unittest

import test_maintainers
from test_audit import bundle
from agpm.dsh_manifest import registration_order
from agpm.imports import candidates, select_folder
from agpm.package import archive, digest, executables, inspect_bundle


def sample():
    plugins = [
        dict(path="plugins/ui", name="@demo/ui", version="4.0.0", requires=["service", "viewer"],
             optional=["not-included"]),
        dict(path="plugins/service", name="service", version="4.0.0"),
        dict(path="plugins/viewer", name="viewer", version="1.0.0", embedded=True),
    ]
    meta = dict(schemaVersion=1, type="dsh", name="demo", version="1.0.0", title="工作流", description="项目",
                dsh=dict(plugins=plugins, node=22, python="3.10", services=["webServer"], files=["runner.py"]))
    files = {"plugin.json": json.dumps(meta), "runner.py": "raise Exception('never execute')"}
    for p in plugins:
        base = p["path"] + "/"
        package = dict(name=p["name"], version=p["version"], private=True)
        if not p.get("embedded"):
            package["dsh"] = dict(bundle=dict(patch="./patch.yml"))
            files[base + "patch.yml"] = "- insert:\n    - name: '" + p["name"] + "'\n"
        files[base + "package.json"] = json.dumps(package)
        files[base + "index.js"] = "throw Error('never execute')"
    return meta, files


class DshPackage(unittest.TestCase):
    def test_includes_nested_resources_excludes_hidden_and_cached_files(self):
        meta, files = sample()
        files.update({"plugins/ui/plugin.json": "{}", "skills/a/SKILL.md": "nested"})
        excluded = (".env", ".agents/notes.md", "plugins/ui/node_modules/a.js", "keys/signing.key",
                    "out/__pycache__/runner.pyc", "plugins/.npmrc")
        dirty = {**files, **dict.fromkeys(excluded, "private")}
        with self.assertRaises(ValueError):
            inspect_bundle(bundle(dirty), meta)
        data = bundle({"repo/" + k: v for k, v in dirty.items()})
        choice, = candidates(archive(data))
        self.assertEqual(choice["manifest"], meta)
        self.assertCountEqual(choice["files"], files)
        self.assertCountEqual(inspect_bundle(select_folder(data, "repo"), meta), files)
        with self.assertRaisesRegex(ValueError, "根目录"):
            select_folder(data, "repo/plugins/ui")
        self.assertEqual([p["name"] for p in registration_order(meta["dsh"])], ["service", "@demo/ui"])

    def test_single_root_and_client_entry(self):
        meta, files = sample()
        meta["dsh"] = {"plugins": [dict(name="demo", path=".", version="1.0.0")]}
        package = dict(name="demo", version="1.0.0", dsh=dict(bundle=dict(patch=["./a.yml", "./b.yml"]), client={}),
                       exports={".": "./index.js", "./client": "./client.js"})
        files = {"plugin.json": json.dumps(meta), "package.json": json.dumps(package), "index.js": "export {}",
                 "client.js": "export {}", "a.yml": "[]", "b.yml": "[]"}
        self.assertCountEqual(inspect_bundle(bundle(files), meta), files)
        for missing in ("client.js", "index.js", "b.yml"):
            with self.subTest(missing=missing), self.assertRaises(ValueError):
                candidates(archive(bundle({k: v for k, v in files.items() if k != missing})))

    def test_rejects_bad_plugins_and_dependencies(self):
        meta, files = sample()
        data = bundle(files)
        for change in (dict(name="@deepseek-ai/dsh"), dict(name="--help"), dict(path="../ui"), dict(path="/ui"),
                       dict(embedded=1), dict(name="@demo/ui"), dict(path="plugins/ui"), dict(version="4.1.0"),
                       dict(requires=["absent"]), dict(requires=["@demo/ui"]), dict(requires=["service"]),
                       dict(optional=[[]]), dict(optional=["viewer"], requires=["viewer"]), dict(required=["typo"])):
            candidate = deepcopy(meta)
            candidate["dsh"]["plugins"][1].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                inspect_bundle(data, candidate)
        for change in (dict(plugins=[]), dict(plugins=meta["dsh"]["plugins"][2:]), dict(node=True),
                       dict(python="3.10; exit"), dict(services=["a b"]), dict(files=["missing.py"])):
            with self.subTest(change=change), self.assertRaises(ValueError):
                inspect_bundle(data, dict(meta, dsh={**meta["dsh"], **change}))
        for change in (dict(mcp={}), dict(references=["external@1.0.0"])):
            with self.subTest(change=change), self.assertRaises(ValueError):
                inspect_bundle(data, dict(meta, **change))

    def test_rejects_missing_or_external_dependencies(self):
        meta, files = sample()
        path = "plugins/service/package.json"
        for change in (dict(name="other"), dict(dependencies={"external": "latest"}),
                       dict(dsh=dict(bundle=dict(patch="../ui/patch.yml"))), dict(dsh="bad")):
            package = {**json.loads(files[path]), **change}
            with self.subTest(change=change), self.assertRaises(ValueError):
                inspect_bundle(bundle({**files, path: json.dumps(package)}), meta)


class DshDistribution(unittest.TestCase):
    setUp = test_maintainers.Maintainers.setUp
    member = test_maintainers.Maintainers.member
    review = test_maintainers.Maintainers.review
    root = "/api/t/team"

    def test_publish_signed_whole_package_and_revoke(self):
        meta, files = sample()
        files["bin/demo.sh"] = "#!/bin/sh\nexit 1"
        source = {"bundle": ("demo.zip", bundle(files))}
        preview = self.owner.post(self.root + "/preview", files=source).raise_for_status().json()
        data = dict(preview_token=preview["token"], publish_now="true", intent="create", scope="team")
        bad = dict(meta, dsh=dict(meta["dsh"], files=["absent"]))
        self.assertEqual(self.owner.post(self.root + "/v2/releases",
                                        data=dict(data, manifest=json.dumps(bad))).status_code, 422)
        self.owner.post(self.root + "/v2/releases", data=dict(data, manifest=json.dumps(meta))).raise_for_status()
        row, = self.dev.get("/api/catalog", params=dict(visible=True, kind="dsh", q="@demo/ui")).json()
        self.assertEqual(row["manifest"], meta)
        path = self.root + "/releases/demo/1.0.0"
        self.assertEqual(self.other.get(path + "/artifact").status_code, 404)
        item = self.dev.get(path).raise_for_status().json()
        self.server.signing_key.public_key().verify(base64.b64decode(item["signature"]), item["descriptor"].encode())
        desc = json.loads(item["descriptor"])
        self.assertEqual(desc["manifest"]["dsh"], meta["dsh"])
        content = self.dev.get(path + "/artifact").raise_for_status().content
        self.assertEqual(digest(content), desc["sha256"])
        self.assertCountEqual(archive(content), files)
        event = dict(id="a" * 32, name="demo", version="1.0.0", agent="dsh", stage="installed")
        self.assertEqual(self.dev.post(self.root + "/events", json=dict(event, agent="codex")).status_code, 422)
        self.dev.post(self.root + "/events", json=event).raise_for_status()
        self.assertEqual(self.admin.get(self.root + "/metrics").json()["agents"], [dict(agent="dsh", total=1)])
        new = dict(meta, version="1.1.0", dsh=dict(meta["dsh"], node=24))
        self.owner.post(self.root + "/v2/releases", data=dict(
            manifest=json.dumps(new), intent="update", revision=item["revision"], base_version="1.0.0",
            publish_now="true", release_notes="更新运行环境"), files=source).raise_for_status()
        diff = self.dev.get(self.root + "/releases/demo/1.1.0/compare?base=1.0.0").raise_for_status().json()
        self.assertEqual((diff["before"]["dsh"]["node"], diff["after"]["dsh"]["node"]), (22, 24))
        updated = self.dev.get(self.root + "/releases/demo/1.1.0/artifact").raise_for_status().content
        self.assertEqual(json.loads(archive(updated)["plugin.json"]), new)
        self.assertEqual(diff["files"]["changed"], ["plugin.json"])
        self.assertEqual(executables(updated), {"bin/demo.sh"})
        self.review("1.0.0", "revoke", self.admin).raise_for_status()
        self.assertEqual(self.dev.get(path + "/artifact").status_code, 404)
