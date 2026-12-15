import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

from agpm import cli
from agpm.imports import candidates
from agpm.package import archive, validate_inputs


class PackageValidation(unittest.TestCase):
    def test_windows_binding_preserves_legacy_handle(self):
        import ntpath
        path = "C:/Project/Skill"
        old = dict(origin=cli.SERVER, tenant="team", name="demo", agent="codex", path=path)
        with patch.object(cli, "os", SimpleNamespace(name="nt", path=ntpath)):
            args = ("team", "demo", "codex")
            self.assertEqual(cli.binding_id(*args, path), cli.binding_id(*args, path.lower()))
            self.assertEqual(cli.binding_id(*args, path.lower(), {"legacy":old}), "legacy")
            with self.assertRaises(cli.ClientError):
                cli.binding_id(*args, path, {"one":old, "two":old})

    def test_preview_rejects_invalid_inputs(self):
        for inputs in ({}, [None], [{"id": "token", "type": "string", "required": "false"}],
                       [{"id": "color", "type": "enum", "choices": [{"value": "blue"}], "default": "red"}]):
            with self.subTest(inputs=inputs), self.assertRaises(ValueError):
                candidates({"plugin.json": json.dumps({"type": "mcp", "inputs": inputs}).encode()})

    def test_optional_enum_can_be_skipped(self):
        meta = {"inputs": [{"id": "color", "type": "enum", "choices": [{"value": "blue"}]}],
                "mcp": {"env": {"COLOR": {"input": "color"}}}}
        validate_inputs(meta)
        with patch("sys.stdin.isatty", return_value=True), patch("builtins.input", return_value=""):
            self.assertEqual(cli.input_values(meta, "example"), {"COLOR": ""})

    def test_dot_is_not_a_file(self):
        stream = io.BytesIO()
        with ZipFile(stream, "w") as bundle:
            bundle.writestr(".", b"invalid")
        with self.assertRaises(ValueError):
            archive(stream.getvalue())


class LocalBindings(unittest.TestCase):
    def test_reject_invalid_market_addresses(self):
        for url in ("https://host:65536", "https://host:bad", "https://@host", "https://bad host"):
            with self.subTest(url=url), patch.object(cli, "SERVER", url), self.assertRaises(cli.ClientError):
                cli.secure_origin()

    def test_project_and_version_must_match(self):
        args = SimpleNamespace(plugin="team/demo@1.0.0", tenant="team", scope="project", agent="codex")
        entry = dict(origin=cli.SERVER, name="demo", tenant="team", scope="project", agent="codex",
                     kind="skill", version="1.0.0", path=str(Path.cwd() / "sub/.agents/skills/demo"))
        index = {"handle": entry}
        self.assertFalse(cli.existing(index, args))
        entry["path"] = str(Path.cwd() / ".agents/skills/demo")
        self.assertEqual(cli.existing(index, args), [("handle", entry)])
        args.plugin = "team/demo@1.0.1"
        self.assertFalse(cli.existing(index, args))

    def test_uninstall_refuses_linked_parent(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            target = base / "real/demo"
            target.mkdir(parents=True)
            (base / "skills").symlink_to(target.parent, target_is_directory=True)
            entry = {"kind": "skill", "path": str(base / "skills/demo"), "files": {}}
            with self.assertRaises(cli.ClientError):
                cli.verify_local("handle", entry, handshake=False)
