import io
import json
import shlex
import unittest
from contextlib import redirect_stdout, redirect_stderr
from unittest.mock import patch

from agpm import cli, __version__


class HelpTests(unittest.TestCase):
    def invoke(self, *args, status=0):
        out = io.StringIO()
        with patch("sys.argv", ["agpm", *args]), redirect_stdout(out), redirect_stderr(io.StringIO()), \
                patch.object(cli, "select_market", side_effect=AssertionError), \
                patch.object(cli, "market_command", side_effect=AssertionError), \
                patch.object(cli, "run", side_effect=AssertionError), self.assertRaises(SystemExit) as result:
            cli.main()
        self.assertEqual(result.exception.code, status)
        return out.getvalue()

    def test_topic_is_optional(self):
        args = json.loads(self.invoke("help", "help", "--json"))["arguments"]
        self.assertFalse(next(a for a in args if a["name"] == "topic")["required"])

    def test_aliases(self):
        for path in ([], ["install"], ["market"], ["market", "add"], ["run"]):
            self.assertEqual(self.invoke("help", *path), self.invoke(*path, "--help"))
        self.assertIn("不会启动", self.invoke("help", "install"))
        self.assertIn("握手", self.invoke("help", "verify"))

    def test_noninteractive_install(self):
        notes = json.loads(self.invoke("help", "install", "--json"))["notes"]
        self.assertIn("非交互预演和安装都须指定 --agent", notes)
        self.assertIn("获授权后加 --yes", notes)
        self.assertIn(notes, self.invoke("install", "--help"))

    def test_json(self):
        data = json.loads(self.invoke("help", "--json"))
        self.assertEqual(data["version"], __version__)
        self.assertEqual(data["schema_version"], 1)
        self.assertEqual(data["commands"]["install"], json.loads(self.invoke("help", "install", "--json")))
        scope = next(a for a in data["commands"]["install"]["arguments"] if a["name"] == "scope")
        self.assertEqual(scope["choices"], ["user", "project"])
        self.assertEqual(scope["default"], "user")
        parser = cli.build_parser()

        def check(node):
            self.assertTrue(node["description"] and node["examples"])
            for arg in node["arguments"]:
                self.assertTrue(arg["help"], arg)
            for example in node["examples"]:
                parser.parse_args(shlex.split(example)[1:])
            for child in node["commands"].values():
                check(child)
        check(data)

    def test_invalid_topic(self):
        for path in (["unknown"], ["install", "demo"], ["market", "bad"], ["run", "binding"]):
            self.assertEqual(self.invoke("help", *path, "--json", status=2), "")
