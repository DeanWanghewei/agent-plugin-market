"""Use a disposable profile. Model DSH/pnpm state, never import the plugin."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from agpm import cli, dsh
from agpm.package import digest
from test_audit import bundle
from test_dsh_package import sample


class DshInstall(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, dict(HOME=str(root), DSH_HOME=str(root / "DSH"),
                                                       AGPM_DSH_BIN=sys.executable), clear=True))
        self.enterContext(patch.multiple(cli, STATE=root / "hub state", SERVER="https://one.example", PROFILE={}))
        self.enterContext(patch.object(dsh, "check_runtime"))
        self.native = self.enterContext(patch.object(dsh, "native", side_effect=self.apply))
        self.resolve = self.enterContext(patch.object(cli, "resolve", side_effect=self.release))
        self.api = self.enterContext(patch.object(cli, "api", side_effect=self.api_request))
        self.current = "1.0.0"
        self.bundles = {}
        for version in ("1.0.0", "2.0.0"):
            meta, files = sample()
            meta["version"] = version
            files["plugin.json"] = json.dumps(meta)
            files["runner.py"] = "raise Exception('never run " + version + "')"
            data = bundle(files)
            self.bundles[version] = (dict(manifest=meta, sha256=digest(data)), data)
        self.profile = dsh.profile_dir("web")
        self.manifest = self.profile / "package.json"
        self.service = self.profile / "node_modules/service"

    def release(self, tenant, name, version):
        return self.bundles[version or self.current][0]

    def api_request(self, path, *args, **kwargs):
        if path.endswith("/artifact"):
            return self.bundles[path.split("/")[-2]][1]
        self.assertTrue(path.endswith("/events"))

    def apply(self, profile, action, args):
        manifest = profile / "package.json"
        doc = cli.read_json(manifest, {"dependencies": {}, "dsh": {"profile": {"bundles": ["built-in"]}}})
        deps = doc.setdefault("dependencies", {})
        enabled = doc.setdefault("dsh", {"profile": {"bundles": []}})["profile"]["bundles"]
        for value in args:
            if action == "add":
                folder = Path(value.removeprefix("link:"))
                name = json.loads((folder / "package.json").read_bytes())["name"]
                deps[name] = value
                if name not in enabled:
                    enabled.append(name)
                node = profile / "node_modules" / name
                node.parent.mkdir(parents=True, exist_ok=True)
                node.unlink(missing_ok=True)
                node.symlink_to(folder, target_is_directory=True)
            else:
                # Some Desktop versions leave links even after removing dependencies.
                del deps[value]
                enabled.remove(value)
        cli.save_json(manifest, doc)

    def run_cli(self, action, extra="", *, profile="web", code=0):
        params = ["agpm", action, "team/demo", "--agent", "dsh", "--yes"]
        if profile:
            params += ["--dsh-profile", profile]
        output = StringIO()
        with patch.object(sys, "argv", [*params, *extra.split()]), redirect_stdout(output), redirect_stderr(output):
            result = cli.main()
        self.assertEqual(result, code, output.getvalue())
        return output.getvalue()

    def entry(self):
        return next(iter(cli.read_json(cli.index_file(), {}).values()))

    def test_preflight_and_duplicate(self):
        descriptor, _ = self.bundles[self.current]
        descriptor["source"] = dict(kind="git", name="workflow", commit="e"*40, ignored="private")
        descriptor["manifest"]["permissions"] = dict(files="read")
        preview = self.run_cli("install", "--dry-run")
        for field in ("workflow", "e"*40, descriptor["sha256"], "read"):
            self.assertIn(field, preview)
        self.assertNotIn("private\"", preview)
        self.run_cli("install", "--scope project", code=1)
        self.run_cli("install", "--agent codex", code=1)
        self.run_cli("install", "--set mode=x", code=1)
        self.run_cli("install", profile="desktop", code=1)
        self.run_cli("install", profile=None, code=1)
        self.assertFalse(cli.STATE.exists())
        self.assertFalse(self.profile.exists())
        self.native.assert_not_called()
        self.run_cli("install")
        self.assertIn("相同版本", self.run_cli("install"))
        self.assertIn("内嵌 viewer", self.run_cli("inspect"))
        self.assertIn("宿主", self.run_cli("verify"))
        self.native.assert_called_once()
        self.assertEqual(list(cli.read_json(self.manifest, {})["dependencies"]), ["service", "@demo/ui"])
        self.assertTrue((Path(self.entry()["path"]) / "plugins/viewer/index.js").is_file())
        self.assertFalse((self.profile / "node_modules/viewer").exists())
        self.assertIn("installed", str(self.api.call_args_list))

    @unittest.skipIf(os.name == "nt", "POSIX lock probe")
    def test_shared_lock_across_state_directories(self):
        import fcntl
        def apply_locked(profile, action, args):
            with (profile.parent / ".agpm-web.lock").open("a") as probe:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.apply(profile, action, args)
        self.native.side_effect = apply_locked
        self.run_cli("install")
        with patch.object(cli, "STATE", cli.STATE.parent / "another"):
            self.run_cli("install", code=1)
        self.run_cli("uninstall")

    def test_order_and_membership_change(self):
        self.run_cli("install")
        self.assertEqual([Path(v).name for v in self.native.call_args.args[2]], ["service", "ui"])
        self.current = "2.0.0"
        meta, files = sample()
        meta["dsh"]["plugins"] = meta["dsh"]["plugins"][1:]
        meta["version"] = self.current
        files["plugin.json"] = json.dumps(meta)
        data = bundle(files)
        self.bundles[self.current] = dict(manifest=meta, sha256=digest(data)), data
        self.run_cli("update")
        self.assertEqual(self.native.call_args.args[1:], ("remove", ["@demo/ui"]))
        self.assertFalse((self.profile / "node_modules/@demo/ui").is_symlink())
        self.run_cli("rollback")
        self.assertTrue((self.profile / "node_modules/@demo/ui").is_symlink())
        self.run_cli("verify")

    def test_upgrade_and_rollback_recheck_access_and_digest(self):
        self.run_cli("install")
        self.current = "2.0.0"
        self.run_cli("update", "--dry-run")
        self.native.assert_called_once()
        self.run_cli("update")
        old_bundle = Path(self.entry()["previous"]["bundle"])
        with patch.object(cli, "resolve", side_effect=cli.ClientError("已撤权")):
            self.run_cli("rollback", code=1)
        data = old_bundle.read_bytes()
        old_bundle.write_bytes(b"changed")
        self.run_cli("rollback", code=1)
        self.assertEqual(self.entry()["version"], "2.0.0")
        old_bundle.write_bytes(data)
        self.run_cli("rollback")
        self.assertEqual(self.entry()["version"], "1.0.0")
        self.run_cli("verify")
        self.run_cli("uninstall")
        self.assertFalse(self.service.is_symlink())
        self.assertEqual(cli.read_json(self.manifest, {})["dsh"]["profile"]["bundles"], ["built-in"])
        self.assertEqual(cli.read_json(cli.index_file(), {}), {})
        self.assertFalse(list((cli.STATE / "archives").glob("*")))

    def test_existing_native_package_and_foreign_market(self):
        cli.save_json(self.manifest, {"dependencies": {"service": "1.0.0"}})
        self.run_cli("install", "--dry-run", code=1)
        self.manifest.unlink()
        self.run_cli("install")
        with patch.dict(os.environ, AGPM_ORIGIN="https://two.example"):
            self.run_cli("install", code=1)
            self.run_cli("uninstall", code=1)
        with patch.dict(os.environ, DSH_HOME=str(cli.STATE.parent / "other")):
            self.run_cli("verify", code=1)
        self.run_cli("verify")
        self.native.assert_called_once()

    def test_profile_isolation_and_local_edits(self):
        self.run_cli("install")
        cli.save_json(dsh.profile_dir("desktop") / "package.json", {})
        self.run_cli("install", profile="desktop")
        self.run_cli("uninstall", profile="desktop")
        self.run_cli("verify")
        path = Path(self.entry()["path"]) / "runner.py"
        saved = path.read_bytes()
        path.write_text("my changes")
        self.current = "2.0.0"
        self.run_cli("update", code=1)
        self.run_cli("uninstall", code=1)
        path.write_bytes(saved)
        self.service.unlink()
        self.service.symlink_to(self.profile, target_is_directory=True)
        self.run_cli("verify", code=1)
        self.run_cli("uninstall", code=1)
        self.assertTrue(self.service.is_symlink())

    def test_partial_install_is_compensated(self):
        def failure(profile, action, args):
            self.apply(profile, action, args[:1])
            if action == "add":
                raise cli.ClientError("模拟注册中断")
        self.native.side_effect = failure
        self.run_cli("install", code=1)
        self.assertFalse(self.service.is_symlink())
        self.assertFalse(cli.index_file().exists())
        self.assertFalse(list((cli.STATE / "dsh").glob("*/*")))
        self.native.side_effect = self.apply
        self.run_cli("install")
        self.run_cli("verify")

    def test_pending_recovery_on_retry(self):
        self.run_cli("install")
        def failure(profile, action, args):
            if self.native.call_count == 2:
                self.apply(profile, action, args[:1])
            raise cli.ClientError("模拟原生安装器暂时不可用")
        self.native.side_effect = failure
        self.current = "2.0.0"
        self.assertIn("恢复", self.run_cli("update", code=1))
        self.assertEqual(self.entry()["version"], "1.0.0")
        count = self.native.call_count
        self.run_cli("update", "--dry-run", code=1)
        self.assertEqual(self.native.call_count, count)
        self.native.side_effect = self.apply
        self.run_cli("update")
        self.assertEqual(self.entry()["version"], "2.0.0")
        self.run_cli("verify")
        self.run_cli("rollback")
        self.run_cli("verify")

    def test_uninstall_after_interrupted_cleanup(self):
        self.run_cli("install")
        self.current = "2.0.0"
        self.run_cli("update")
        old = self.entry()
        with patch.object(dsh, "discard", side_effect=OSError):
            self.run_cli("uninstall")
        self.assertEqual(cli.read_json(cli.index_file(), {}), {})
        self.assertTrue(Path(old["path"]).exists())
        self.resolve.side_effect = AssertionError("recovery must work offline")
        self.run_cli("uninstall")
        self.assertFalse(Path(old["path"]).exists())
        self.assertFalse(list((cli.STATE / "dsh").glob("*/*")))
        self.assertFalse(list((cli.STATE / "archives").glob("*.zip")))

    def test_pending_first_install_requires_owned_journal(self):
        def failure(profile, action, args):
            if action == "add":
                self.apply(profile, action, args[:1])
            raise cli.ClientError("模拟断电")
        self.native.side_effect = failure
        self.run_cli("install", code=1)
        pending, = (cli.STATE / "dsh").glob("*/pending.json")
        saved = pending.read_bytes()
        record = json.loads(saved)
        record["after"]["profile_dir"] = str(self.profile.parent / "other")
        cli.save_json(pending, record)
        self.native.reset_mock()
        self.run_cli("uninstall", code=1)
        saved_path = pending.with_suffix(".backup")
        pending.rename(saved_path)
        pending.symlink_to(saved_path)
        self.run_cli("install", code=1)
        self.run_cli("uninstall", code=1)
        self.native.assert_not_called()
        self.assertTrue(self.service.is_symlink())
        pending.unlink()
        pending.write_bytes(saved)
        self.resolve.side_effect = AssertionError("recovery must work without a release")
        self.native.side_effect = self.apply
        self.run_cli("uninstall")
        self.assertFalse(self.service.is_symlink())
        self.assertFalse(pending.exists())
