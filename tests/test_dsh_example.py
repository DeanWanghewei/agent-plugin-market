"""Exercise the AI Workflow packer against an isolated source tree."""
import json
from pathlib import Path
import runpy
import tempfile
import unittest

from agpm.dsh_manifest import registration_order
from agpm.imports import candidates, select_folder
from agpm.package import inspect_bundle


EXAMPLE = runpy.run_path(str(Path(__file__).resolve().parents[1] / "examples/ai-workflow/pack.py"))


class WorkflowExampleTest(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root, self.out = directory / "source", directory / "output"
        for name in EXAMPLE["RUNTIME"]:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.name == "package.json":
                pkg = dict(name="@local/" + path.parent.name, version="4.0.0",
                           dsh={"bundle": {"patch": "./cordis.patch.yml"}})
                path.write_text(json.dumps(pkg))
            elif path.name == "cordis.patch.yml":
                path.write_text(f"- insert:\n    - id: {path.parent.name}\n      name: '@local/{path.parent.name}'\n")
            else:
                path.write_text("unused")

    def test_zip_and_external_manifest(self):
        for name in ("test_dsh.py", ".env", "board.json", "plugins/dsh-workflow-project/scratch.py"):
            (self.root / name).write_text("excluded")
        EXAMPLE["pack"](self.root, self.out, "4.0.1")
        archive = (self.out / "ai-workflow-4.0.1.zip").read_bytes()
        manifest = (self.out / "plugin.json").read_bytes()
        meta = json.loads(manifest)
        files = inspect_bundle(select_folder(archive, ""), meta)
        self.assertEqual(files["plugin.json"], manifest)
        self.assertEqual(candidates(files)[0]["manifest"], meta)
        self.assertNotIn(b"excluded", files.values())
        self.assertTrue({"session_replay.py", "plugins/dsh-workflow-board/picker.css",
                         "plugins/dsh-code-viewer/syntax.js"} <= files.keys())
        self.assertEqual([item["name"] for item in registration_order(meta["dsh"])],
                         ["@local/dsh-workflow-project", "@local/dsh-workflow-board"])
        with self.assertRaises(FileExistsError):
            EXAMPLE["pack"](self.root, self.out)

    def test_reject_redirected_or_missing_runtime(self):
        source = self.root / "execution.py"
        source.unlink()
        with self.assertRaises(FileNotFoundError):
            EXAMPLE["pack"](self.root, self.out)
        source.symlink_to(self.root / "providers.py")
        with self.assertRaisesRegex(ValueError, "链接"):
            EXAMPLE["pack"](self.root, self.out)
        self.assertFalse(self.out.exists())

    def test_check_board_assets_without_including_arbitrary_new_files(self):
        board = self.root / "plugins/dsh-workflow-board/index.js"
        board.write_text("read('../../assessment.js')")
        with self.assertRaisesRegex(ValueError, "assessment.js"):
            EXAMPLE["pack"](self.root, self.out)
        (self.root / "assessment.js").write_text("export {}")
        (self.root / "unreviewed.js").write_text("private")
        board.write_text("read('../../unreviewed.js')")
        with self.assertRaisesRegex(ValueError, "unreviewed.js"):
            EXAMPLE["pack"](self.root, self.out)
        board.write_text("read('../../assessment.js')")
        EXAMPLE["pack"](self.root, self.out)
        paths = json.loads((self.out / "plugin.json").read_bytes())["dsh"]["files"]
        self.assertIn("assessment.js", paths)
        self.assertNotIn("unreviewed.js", paths)
