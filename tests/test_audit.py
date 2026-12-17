import io
import json
import os
import platform
import sqlite3
import sys
import tempfile
import unittest
from contextlib import chdir, redirect_stdout, redirect_stderr
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from agpm import cli, __version__
from agpm.imports import candidates, select_folder
from agpm.package import archive, digest, document_bundle, executables, inspect_bundle
from agpm.signing import load_signing_key
from fixture_launcher import launcher


def bundle(files):
    stream = io.BytesIO()
    with ZipFile(stream, "w") as z:
        for name, text in files.items():
            entry = ZipInfo(name)
            entry.external_attr = (0o755 if name.endswith(".sh") else 0o644) << 16
            z.writestr(entry, text)
    return stream.getvalue()


def skill(name="demo"):
    return f"---\nname: {name}\ndescription: hello\n---\n".encode()


class Audit(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.root / "home")}, clear=True))
        self.enterContext(patch.object(cli, "STATE", self.root / "state"))
        self.enterContext(patch.object(cli, "PROFILE", {}))
        self.enterContext(patch.object(cli, "SERVER", "http://127.0.0.1:8000"))
        self.enterContext(patch.object(sys.stdin, "isatty", return_value=False))
        self.enterContext(chdir(self.root))
        self.meta = dict(schemaVersion=1, type="skill", name="demo", title="Demo", description="Test", version="1.0.0")

    def command(self, args):
        with patch.object(sys, "argv", ["agpm", *args.split()]):
            return cli.main()

    def release(self, data):
        descriptor = dict(manifest=self.meta.copy(), sha256=digest(data))
        self.enterContext(patch.object(cli, "resolve", return_value=descriptor))
        self.enterContext(patch.object(cli, "api", return_value=data))

    def test_update_scope_and_permissions(self):
        data = bundle({"SKILL.md": skill(), "child/SKILL.md": skill("child"), "scripts/a.sh": "echo ok"})
        selected = select_folder(data, "")
        self.assertNotIn("child/SKILL.md", archive(selected))
        self.assertEqual(executables(selected), {"scripts/a.sh"})
        self.release(selected)
        self.assertEqual(self.command("update team/demo --yes"), 1)
        install = "install team/demo --scope project --agent codex"
        self.assertEqual(self.command(install), 1)
        self.assertFalse(cli.index_file().exists())
        self.assertEqual(self.command(install + " --yes"), 0)
        self.assertEqual(Path(".agents/skills/demo/scripts/a.sh").stat().st_mode & 0o777, 0o700)
        self.meta["version"] = "2.0.0"
        self.release(bundle({"SKILL.md": skill() + b"next"}))
        self.assertEqual(self.command("update team/demo@2.0.0 --yes"), 0)
        self.assertTrue(Path(".agents/skills/demo/SKILL.md").read_bytes().endswith(b"next"))
        self.assertFalse((Path.home() / ".agents").exists())
        self.assertEqual(self.command("uninstall team/demo"), 1)
        self.assertEqual(self.command("uninstall team/demo --yes"), 0)
        self.assertFalse(list((cli.STATE / "archives").glob("*.zip")))

    def test_mcp_rollback(self):
        machine = {"aarch64": "arm64", "x86_64": "amd64"}.get(platform.machine(), platform.machine())
        tag = platform.system().lower() + "-" + machine
        self.meta.update(type="mcp", mcp=dict(transport="stdio", executables={tag: "run"}))
        script = b"""#!/bin/sh
read line
echo log
echo '{"jsonrpc":"2.0","method":"notification"}'
echo '{"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2024-11-05"}}'
"""
        data = bundle({"run": script})
        self.release(data)
        original = launcher(cli.STATE)
        with patch.object(cli.shutil, "which", return_value=original):
            self.assertEqual(self.command("install team/demo --agent codex --yes"), 0)
        old = cli.STATE / "runtime" / digest(data)
        old.rename(self.root / "missing")
        self.meta["version"] = "2.0.0"
        self.release(bundle({"run": script + b"\n"}))
        with patch.object(cli.shutil, "which", return_value="/new/agpm"):
            self.assertEqual(self.command("update team/demo --yes"), 0)
        self.meta["version"] = "1.0.0"
        self.release(data)
        self.assertEqual(self.command("rollback team/demo --yes"), 0)
        self.assertTrue((old / "run").is_file())
        self.assertIn(original, (Path.home() / ".codex/config.toml").read_text())
        self.assertEqual(self.command("verify team/demo --yes"), 0)
        Path(original).rename(self.root / "broken")
        self.assertEqual(self.command("verify team/demo --yes"), 1)
        self.assertEqual(self.command("uninstall team/demo --yes"), 0)
        self.assertFalse(old.exists())

    def test_npm_launcher_uses_current_environment(self):
        machine = {"aarch64": "arm64", "x86_64": "amd64"}.get(platform.machine(), platform.machine())
        tag = platform.system().lower() + "-" + machine
        self.meta.update(type="mcp", mcp=dict(transport="stdio", executables={tag: "run"}))
        self.release(bundle({"run": """#!/bin/sh
read line
echo '{"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2024-11-05"}}'
"""}))
        os.environ["AGPM_NPM_LAUNCHER"] = "/example/agpm.cjs"
        self.assertEqual(self.command("install team/demo --agent codex --yes"), 0)
        current = cli.STATE / "python/current"
        current.parent.mkdir()
        current.symlink_to(self.root / "unavailable", target_is_directory=True)
        self.assertEqual(self.command("verify team/demo --yes"), 1)
        replacement = current.with_name("replacement")
        replacement.symlink_to(Path(sys.executable).parent.parent, target_is_directory=True)
        replacement.replace(current)
        self.assertEqual(self.command("verify team/demo --yes"), 0)

    def test_mcp_noninteractive(self):
        machine = {"aarch64": "arm64", "x86_64": "amd64"}.get(platform.machine(), platform.machine())
        tag = platform.system().lower() + "-" + machine
        self.enterContext(patch.object(cli.shutil, "which", return_value=launcher(cli.STATE)))
        fields = [{"id": "folder", "type": "string", "default": "/tmp"},
                  {"id": "mode", "type": "enum", "choices": [{"value": "fast"}]}]
        self.meta.update(type="mcp", inputs=fields, mcp=dict(transport="stdio", executables={tag: "run"},
                         env={"FOLDER": {"input": "folder"}, "MODE": {"input": "mode"}}))
        data = bundle({"run": "test"})
        self.release(data)
        install = "install team/demo --agent codex --yes"
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(self.command(install + " --dry-run"), 0)
            self.assertIn("/tmp", out.getvalue())
            self.assertIn("fast", out.getvalue())
        with patch.object(cli, "report") as report:
            for option in ("--set mode=unknown", "--set unknown=tmp", "--set mode=fast --set mode=fast"):
                self.assertEqual(self.command(install + " " + option), 1)
            fields.append(dict(id="password", type="secret"))
            with redirect_stderr(io.StringIO()) as err:
                self.assertEqual(self.command(install + " --set password=private"), 1)
                self.assertNotIn("private", err.getvalue())
            self.assertEqual(self.command(install), 1)
            fields.pop()
            fields[1]["required"] = True
            self.assertEqual(self.command(install), 1)
            report.assert_not_called()
            cli.api.assert_not_called()
        fields[1]["required"] = False
        self.assertEqual(self.command(install), 0)
        def current():
            return next(iter(cli.read_json(cli.index_file(), {}).values()))
        self.assertEqual(current()["env"], {"FOLDER": "/tmp", "MODE": ""})
        self.assertTrue(Path(current()["runtime"]).is_dir())
        self.assertEqual(self.command("configure team/demo --yes --set folder=a=b --set mode=fast"), 0)
        self.assertEqual(current()["env"], {"FOLDER": "a=b", "MODE": "fast"})
        self.meta["version"] = "2.0.0"
        self.release(data)
        self.assertEqual(self.command("update team/demo --yes --set folder=/var"), 0)
        with redirect_stdout(io.StringIO()) as out, patch.object(cli, "resolve", side_effect=AssertionError):
            self.assertEqual(self.command("inspect team/demo"), 0)
            self.assertIn("/var", out.getvalue())

    def test_partial_configuration_preserves_secrets(self):
        machine = {"aarch64": "arm64", "x86_64": "amd64"}.get(platform.machine(), platform.machine())
        tag = platform.system().lower() + "-" + machine
        self.enterContext(patch.object(cli.shutil, "which", return_value=launcher(cli.STATE)))
        self.meta.update(type="mcp", inputs=[dict(id="folder", type="string"),
                                             dict(id="token", type="secret", required=True)],
                         mcp=dict(transport="stdio", executables={tag: "run"},
                                  env={"FOLDER": {"input": "folder"}, "TOKEN": {"input": "token"}}))
        self.release(bundle({"run": "test"}))
        with patch.object(sys.stdin, "isatty", return_value=True), patch.object(cli, "keyring_backend"), \
                patch.object(cli.getpass, "getpass", return_value="fixture"):
            self.assertEqual(self.command("install team/demo --agent codex --yes --set folder=/old"), 0)
        def current():
            return next(iter(cli.read_json(cli.index_file(), {}).values()))
        old = current()
        with patch.object(cli, "keyring_backend") as backend:
            for tty in (False, True):
                with patch.object(sys.stdin, "isatty", return_value=tty):
                    self.assertEqual(self.command(f"configure team/demo --yes --set folder=/{tty}"), 0)
                    self.assertEqual(current()["env"], {"TOKEN": {"secret": "token"}, "FOLDER": f"/{tty}"})
                    self.assertEqual(current()["secret_scope"], old["secret_scope"])
                    self.assertEqual(current()["secret_keys"], ["token"])
            self.assertEqual(self.command("configure team/demo --yes --set token=bad"), 1)
            backend.assert_not_called()

    def test_nested_script_mode(self):
        stream = io.BytesIO()
        with ZipFile(stream, "w") as z:
            z.writestr("nested/SKILL.md", skill())
            info = ZipInfo("nested/scripts/run")
            info.create_system = 0
            z.writestr(info, "#!/bin/sh")
        with ZipFile(io.BytesIO(select_folder(stream.getvalue(), "nested"))) as z:
            self.assertTrue(z.getinfo("scripts/run").external_attr >> 16 & 0o100)

    def test_export_verified_document(self):
        self.meta.update(type="role")
        self.release(document_bundle(self.meta, "文档正文"))
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(self.command("export team/demo@1.0.0"), 0)
            self.assertEqual(out.getvalue(), "文档正文")
        cli.api.return_value = b"modified"
        self.assertEqual(self.command("export team/demo@1.0.0"), 1)

    def test_managed_adaptation(self):
        name = "s"*64
        self.meta["name"] = name
        stream = io.BytesIO()
        with ZipFile(stream, "w") as z:
            z.writestr("SKILL.md", skill(name))
            for filename in ("scripts/run.sh", "bin/script", "other.sh"):
                info = ZipInfo(filename)
                info.create_system = 0
                z.writestr(info, "#!/bin/sh\necho old")
        self.release(stream.getvalue())
        arg = " team/" + name + " --yes"
        self.assertEqual(self.command("install" + arg + " --agent codex --scope project"), 0)
        root = Path(".agents/skills") / name
        script = root / "scripts/run.sh"
        self.assertEqual(script.stat().st_mode & 0o777, 0o700)
        self.assertFalse(os.access(root / "other.sh", os.X_OK))
        script.write_text("#!/bin/sh\necho fixed")
        self.assertEqual(self.command("verify" + arg), 1)
        (root / "link").symlink_to(script.resolve())
        self.assertEqual(self.command("adapt" + arg), 1)
        (root / "link").unlink()
        self.assertEqual(self.command("adapt" + arg), 0)
        self.assertEqual(self.command("verify" + arg), 0)
        self.meta["version"] = "2.0.0"
        self.release(stream.getvalue())
        self.assertEqual(self.command("update" + arg), 1)
        self.assertIn("fixed", script.read_text())
        self.assertEqual(self.command("adapt" + arg + " --reset"), 0)
        self.assertIn("old", script.read_text())
        self.assertEqual(self.command("update" + arg), 0)
        script.write_text("changed")
        self.assertEqual(self.command("adapt" + arg), 0)
        self.assertEqual(self.command("uninstall" + arg), 0)
        self.assertEqual(list(root.parent.iterdir()), [])

    def test_market_and_permission_errors(self):
        os.environ["AGPM_ORIGIN"] = "https://hub.test/"
        self.assertEqual(self.command("doctor --market https://hub.test"), 0)
        self.assertEqual(self.command("doctor --market https://wrong.test"), 1)
        self.assertEqual(self.command("market add work https://hub.test --tenant team --key " + "ab"*32), 0)
        self.release(bundle({"SKILL.md": skill()}))
        self.assertEqual(self.command("install demo@1.0.0 --agent codex --yes"), 0)
        cli.resolve.assert_called_once_with("team", "demo", "1.0.0")
        with patch.object(cli, "lock", side_effect=PermissionError(13, "blocked", "/blocked")), redirect_stderr(io.StringIO()) as err:
            self.assertEqual(self.command("verify demo"), 1)
            self.assertIn("/blocked", err.getvalue())

    def test_validation(self):
        for text in [skill("My Skill"), skill("\ndemo"), b"\xff"]:
            with self.assertRaises(ValueError):
                candidates({"SKILL.md": text})
            with self.assertRaises(ValueError):
                inspect_bundle(bundle({"SKILL.md": text}), self.meta)
        with self.assertRaisesRegex(ValueError, "inputs"):
            inspect_bundle(bundle({"SKILL.md": skill()}), dict(self.meta, inputs=[dict(id="token", type="secret")]))

    def test_format_guidance(self):
        Path("plugin.json").write_text(json.dumps(dict(self.meta, version="01.0.0")))
        Path("demo.zip").write_bytes(bundle({"SKILL.md": skill()}))
        for command, hint in (
            ("search demo --tenant DataAnalys", "data-analys"),
            ("search demo --tenant " + "a" * 51, "50"),
            ("market add work https://hub.test --tenant " + "a" * 51, "50"),
            ("install DataAnalys/demo --agent codex", "data-analys"),
            ("install team/CodeReview --agent codex", "code-review"),
            ("install team/" + "a" * 65 + " --agent codex", "64"),
            ("install team/demo@1.0." + "1" * 45 + " --agent codex", "48"),
            ("install team/demo@01.0.0 --agent codex", "前导零"),
            ("push team/demo --manifest plugin.json --bundle demo.zip", "前导零"),
        ):
            with self.subTest(command=command), redirect_stderr(io.StringIO()) as error, patch.object(cli, "api") as api:
                self.assertEqual(self.command(command), 1)
                self.assertIn(hint, error.getvalue())
                api.assert_not_called()

    def test_selection(self):
        with patch.object(sys.stdin, "isatty", return_value=True), patch.object(cli, "detect", return_value=True), \
                patch("builtins.input", return_value="zcode, codex"):
            self.assertEqual(cli.select_targets(SimpleNamespace(agent=None)), ["zcode", "codex"])
        with patch.object(sys.stdin, "isatty", return_value=True), patch.object(cli, "detect", return_value=False), \
                patch("builtins.input", return_value="dsh,another-agent,dsh"):
            self.assertEqual(cli.select_targets(SimpleNamespace(agent=None)), ["dsh", "another-agent"])
        for target in ("", "codex,", "../zcode", "dsh --yes", "a" * 65):
            with self.subTest(target=target), self.assertRaises(cli.ClientError):
                cli.select_targets(SimpleNamespace(agent=target))
        with patch.object(cli.shutil, "which", return_value=None), patch.object(Path, "exists", side_effect=PermissionError):
            self.assertFalse(cli.detect("codex"))

    def test_custom_skill_directory(self):
        data = bundle({"SKILL.md": skill()})
        self.release(data)
        options = " team/demo --scope project --agent antigravity --yes"
        install = "install" + options + " --skills-dir .example/skills"
        target = Path(".example/skills/demo/SKILL.md")
        self.assertEqual(self.command(install + " --dry-run"), 0)
        self.assertFalse(target.exists())
        self.assertEqual(self.command(install), 0)
        self.assertEqual(target.read_bytes(), skill())
        self.assertEqual(self.command("install" + options + " --skills-dir another/skills"), 1)
        self.assertFalse(Path("another").exists())
        self.assertEqual(self.command("verify" + options), 0)
        with chdir(target.parent):
            self.assertEqual(self.command("uninstall" + options), 1)
        self.meta["version"] = "2.0.0"
        self.release(bundle({"SKILL.md": skill() + b"change"}))
        self.assertEqual(self.command("update" + options), 0)
        self.assertTrue(target.read_bytes().endswith(b"change"))
        self.meta["version"] = "1.0.0"
        self.release(data)
        self.assertEqual(self.command("rollback" + options), 0)
        self.assertEqual(target.read_bytes(), skill())
        self.assertEqual(self.command("uninstall" + options), 0)
        self.assertFalse(target.exists())
        self.assertFalse(Path(".zcode").exists())
        self.assertFalse(Path(".agents").exists())

    def test_universal_user_skill(self):
        data = bundle({"SKILL.md": skill()})
        self.release(data)
        options = " --scope user --agent universal"
        args = " team/demo@1.0.0" + options
        target = Path.home() / ".agents/skills/demo"
        self.assertEqual(self.command("install" + args + " --dry-run"), 0)
        self.assertFalse(target.exists())
        for _ in range(2):
            self.assertEqual(self.command("install" + args + " --yes"), 0)
        self.assertTrue((target / "SKILL.md").is_file())
        self.assertEqual(self.command("install team/demo --scope user --agent codex --yes"), 1)
        self.assertEqual(self.command("verify" + args), 0)
        self.meta["version"] = "2.0.0"
        self.release(bundle({"SKILL.md": skill() + b"next"}))
        self.assertEqual(self.command("update team/demo@2.0.0" + options + " --yes"), 0)
        self.assertEqual((target / "SKILL.md").read_bytes(), skill() + b"next")
        self.meta["version"] = "1.0.0"
        self.release(data)
        self.assertEqual(self.command("rollback team/demo" + options + " --yes"), 0)
        self.assertEqual((target / "SKILL.md").read_bytes(), skill())
        self.assertEqual(self.command("uninstall" + args + " --yes"), 0)
        self.assertFalse(target.exists())

    def test_shared_skill_and_invalid_paths(self):
        self.release(bundle({"SKILL.md": skill()}))
        install = "install team/demo --scope user --agent dsh --yes"
        Path.home().mkdir()
        (Path.home() / "linked").symlink_to(self.root, target_is_directory=True)
        for invalid in ("../outside", "/absolute", "a/../b", ".", "~/skills", "linked/skills"):
            with self.subTest(directory=invalid):
                self.assertEqual(self.command(install + " --skills-dir " + invalid), 1)
        self.assertEqual(self.command("install team/demo --agent codex,dsh --yes"), 1)
        self.assertFalse(cli.index_file().exists())
        self.assertEqual(self.command(install), 0)
        self.assertEqual(self.command("install team/demo --agent codex --yes --dry-run"), 1)
        self.assertTrue((Path.home() / ".agents/skills/demo/SKILL.md").is_file())
        self.assertFalse((Path.home() / ".zcode").exists())

    def test_custom_skill_cannot_nest_in_another_install_or_state(self):
        self.release(bundle({"SKILL.md": skill()}))
        install = "install team/demo --scope project --agent dsh --yes"
        self.assertEqual(self.command(install), 0)
        for directory in (".agents/skills/demo/sub", "state/runtime/sample"):
            with self.subTest(directory=directory):
                other = "install team/demo --scope project --agent other --yes --skills-dir " + directory
                self.assertEqual(self.command(other + " --dry-run"), 1)
                self.assertEqual(self.command(other), 1)
                self.assertFalse(Path(directory).exists())
        self.assertEqual(self.command("verify team/demo --agent dsh"), 0)

    @unittest.skipUnless(sys.platform == "darwin", "macOS path aliases")
    def test_first_install_rejects_state_alias(self):
        self.release(bundle({"SKILL.md": skill()}))
        install = "install team/demo --scope project --agent dsh --skills-dir STATE/sub --yes"
        for extra in (" --dry-run", ""):
            with self.subTest(extra=extra):
                self.assertEqual(self.command(install + extra), 1)
        self.assertFalse((cli.STATE / "sub").exists())

    def test_empty_agent_cannot_uninstall_unique_target(self):
        self.release(bundle({"SKILL.md": skill()}))
        self.assertEqual(self.command("install team/demo --agent dsh --yes"), 0)
        with patch.object(sys, "argv", ["agpm", "uninstall", "team/demo", "--agent", "", "--yes"]):
            self.assertEqual(cli.main(), 1)
        self.assertEqual(self.command("verify team/demo --agent dsh"), 0)

    def test_generic_mcp_handoff(self):
        machine = {"aarch64": "arm64", "x86_64": "amd64"}.get(platform.machine(), platform.machine())
        tag = platform.system().lower() + "-" + machine
        self.meta.update(type="mcp", mcp=dict(transport="stdio", executables={tag: "run"}))
        self.release(bundle({"run": """#!/bin/sh
read line
echo '{"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2024-11-05"}}'
"""}))
        command = launcher(cli.STATE)
        self.enterContext(patch.object(cli.shutil, "which", return_value=command))
        options = " team/demo --agent dsh --scope project --yes"
        self.assertEqual(self.command("install" + options + " --skills-dir skills"), 1)
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(self.command("install" + options + " --dry-run"), 0)
            self.assertIn("仅准备 stdio", out.getvalue())
        self.assertFalse(cli.STATE.exists())
        self.assertEqual(self.command("install" + options), 0)
        handle, entry = next(iter(cli.read_json(cli.index_file(), {}).items()))
        path = Path(entry["path"])
        self.assertTrue(path.is_relative_to(cli.STATE))
        launch = {"command": command, "args": ["run", handle]}
        self.assertEqual(json.loads(path.read_text())["mcpServers"]["demo"], launch)
        self.assertFalse(any(Path(name).exists() for name in (".codex", ".zcode", ".dsh", ".agents")))
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(self.command("inspect" + options), 0)
            self.assertIn(json.dumps(launch), out.getvalue())
        with chdir(path.parent):
            self.assertEqual(self.command("uninstall" + options), 1)
        self.assertEqual(self.command("verify" + options), 0)
        self.assertEqual(self.command("uninstall" + options), 0)
        self.assertFalse(path.exists())

    def test_key_migration(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE settings(key TEXT PRIMARY KEY, value BLOB)")
        raw = Ed25519PrivateKey.generate().private_bytes_raw()
        db.execute("INSERT INTO settings VALUES ('signing-key',?)", (raw,))
        for _ in range(2):
            self.assertEqual(load_signing_key(db, self.root).private_bytes_raw(), raw)
        self.assertIsNone(db.execute("SELECT value FROM settings WHERE key='signing-key'").fetchone())
        key = self.root / "signing.key"
        self.assertEqual(key.stat().st_mode & 0o777, 0o600)
        key.rename(self.root / "backup")
        with self.assertRaises(RuntimeError):
            load_signing_key(db, self.root)

    def test_npm_version(self):
        manifest = Path(__file__).resolve().parents[1] / "package.json"
        self.assertEqual(json.loads(manifest.read_text())["version"], __version__)
