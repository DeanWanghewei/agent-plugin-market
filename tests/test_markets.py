import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from agpm import cli


class MarketSelection(unittest.TestCase):
    def test_separate_sessions_and_keys(self):
        def command(*args):
            with patch("sys.argv", ["agpm", *args]), redirect_stdout(io.StringIO()) as out:
                self.assertEqual(cli.main(), 0)
                return out.getvalue()

        with tempfile.TemporaryDirectory() as temp, patch.object(cli, "STATE", Path(temp)), \
                patch.object(cli, "PROFILE", {}), patch.object(cli, "SERVER", ""), patch.dict(os.environ, {}, clear=True):
            first, second = "https://first.example", "https://second.example"
            cli.save_json(cli.STATE / "session.json", {"origin":first, "token":"original"})
            command("market", "add", "one", first, "--tenant", "team", "--key", "ab"*32)
            command("market", "add", "two", second, "--key", "cd"*32)
            self.assertIn(first, command("doctor"))
            with patch.object(cli, "install") as install:
                command("install", "another/demo")
                self.assertEqual(install.call_args.args[0].tenant, "another")
            self.assertEqual(cli.session_for(first)["token"], "original")
            self.assertFalse(cli.session_for(second))
            command("market", "use", "two")
            self.assertIn(first, command("--market", "one", "doctor"))
            self.assertEqual(cli.PROFILE["key"], "ab"*32)
            self.assertIn(second, command("doctor"))
            self.assertEqual(cli.PROFILE["key"], "cd"*32)
            self.assertIn(first, command("doctor", "--market", first))
            cli.save_json(cli.session_path(second), {"origin":second, "token":"other"})
            with patch.object(cli, "api", return_value={}):
                command("logout", "--market", "two")
            self.assertFalse(cli.session_for(second))
            self.assertEqual(cli.session_for(first)["token"], "original")
            with self.assertRaises(cli.ClientError):
                cli.select_market("unknown")
            command("market", "remove", "two")
            self.assertEqual(cli.registry()["default"], "one")
