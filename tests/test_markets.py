import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from agpm import cli


class MarketSelection(unittest.TestCase):
    def test_agent_search_uses_market_not_default_team(self):
        def row(tenant, name):
            return dict(tenant=tenant, tags=["大数据", "C++"], manifest=dict(
                name=name, version="1.0.0", title="Demo", type="mcp", description="说明"))

        page = [row("team", "demo")] + [row("team", f"demo-{i}") for i in range(49)]
        origin = "https://market.example"
        registry = dict(default="work", markets=dict(work=dict(origin=origin, tenant="team")))
        args = ["agpm", "search", "a & b", "--type", "mcp", "--tag", "大数据", "--tag", "C++", "--json"]
        with patch("sys.argv", args), patch.object(cli, "registry", return_value=registry), \
                patch.object(cli, "SERVER", ""), patch.object(cli, "PROFILE", {}), patch.dict(os.environ, {}, clear=True), \
                patch.object(cli, "api", side_effect=[page, [row("other", "demo")]]) as api, \
                redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(), 0)
        hits = json.loads(out.getvalue())
        self.assertEqual(len(hits), 51)
        self.assertEqual(hits[0]["ref"], "team/demo@1.0.0")
        self.assertEqual(hits[-1]["ref"], "other/demo@1.0.0")
        self.assertEqual(hits[-1]["market"], origin)
        self.assertEqual(hits[-1]["action"], "install")
        self.assertEqual(hits[-1]["description"], "说明")
        for call, offset in zip(api.call_args_list, ["0", "50"], strict=True):
            url = urlsplit(call.args[0])
            self.assertEqual(url.path, "/catalog")
            self.assertEqual(parse_qs(url.query), dict(visible=["true"], brief=["true"], q=["a & b"],
                             tag=["大数据", "C++"], kind=["mcp"], limit=["50"], offset=[offset]))

    def test_search_legacy_catalog_omits_management_rows(self):
        meta = dict(name="demo", version="1.0.0", title="Demo", type="skill", description="说明")
        item = dict(tenant="one", manifest=meta, status="published", paths=["team"])
        args = cli.build_parser().parse_args(["search", "--tenant", "one", "--json"])
        with patch.object(cli, "api", return_value=[item, dict(item, status="pending"), dict(item, paths=[])]), \
                redirect_stdout(io.StringIO()) as out:
            cli.search(args)
            self.assertEqual([r["ref"] for r in json.loads(out.getvalue())], ["one/demo@1.0.0"])
            args.tag = ["测试"]
            with self.assertRaisesRegex(cli.ClientError, "0.10.0"):
                cli.search(args)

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
