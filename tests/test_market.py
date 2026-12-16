import io
import json
import os
import subprocess
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

from fastapi.testclient import TestClient
from fixture_launcher import launcher


class MarketFlow(unittest.TestCase):
    def test_publish_install_and_isolate(self):
        from agpm import cli

        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp).resolve()
            repo = directory / "repo"
            repo.mkdir()
            (repo / "SKILL.md").write_text("---\nname: glossary\ndescription: Team glossary\n---\nMirrored version\n")
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            subprocess.run(["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@example.org",
                            "add", "SKILL.md"], check=True)
            subprocess.run(["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@example.org",
                            "-c", "commit.gpgsign=false", "commit", "-qm", "fixture"], check=True)
            settings = {
                "AGPM_DATA": str(directory / "server"),
                "AGPM_DEV_USERS": json.dumps({"alice": "demo-a", "bob": "demo-b", "eve": "demo-e"}),
                "AGPM_SUPER_ADMINS": "bob",
                "AGPM_ORIGIN": "http://127.0.0.1:8000",
                "AGPM_SSO_HOST": "",
                "AGPM_SOURCES": json.dumps({"mirror": {"tenant": "data", "repo": str(repo)}}),
            }
            with patch.dict(os.environ, settings):
                from agpm.server import app, ORIGIN

                def connect(name, password):
                    client = TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN})
                    self.assertEqual(client.post("/api/login", json={"username": name, "password": password}).status_code, 200)
                    return client

                alice = connect("alice", "demo-a")
                bob = connect("bob", "demo-b")
                eve = connect("eve", "demo-e")
                for team, admin in (("data", "bob"), ("other", "eve")):
                    result = bob.post("/api/admin/tenants", json={"id": team, "label": team, "admin": admin})
                    self.assertEqual(result.status_code, 200, result.text)
                root = "/api/t/data"
                self.assertEqual(bob.put(root + "/members", json={"username": "alice", "role": "publisher"}).status_code, 200)
                self.assertEqual(eve.get(root + "/plugins").status_code, 404)

                sample = bob.get("/api/examples/issue-summary.zip").content
                preview = bob.post(root + "/preview", files={"bundle": ("sample.zip", sample)}).json()
                choice = preview["choices"][0]
                self.assertEqual(choice["manifest"]["name"], "issue-summary")
                payload = {"manifest": json.dumps(choice["manifest"]), "preview_token": preview["token"],
                           "publish_now": "true"}
                self.assertEqual(alice.post(root + "/releases", data=payload).status_code, 409)
                self.assertEqual(bob.post(root + "/releases", data=payload).json()["status"], "published")
                self.assertEqual(bob.post(root + "/releases", data=payload).status_code, 409)
                path = root + "/releases/issue-summary/1.0.0"
                sha = json.loads(bob.get(path).json()["descriptor"])["sha256"]
                self.assertEqual(bob.post(path + "/review", json={"decision":"withdraw", "note":"test",
                                                                  "sha256":sha}).status_code, 200)
                remote = root + "/preview"
                self.assertEqual(bob.post(remote, data={"repository":"https://localhost/repo/example"}).status_code, 422)
                preview = alice.post(remote, files={"bundle": ("sample.zip", sample)}).json()
                metadata = dict(preview["choices"][0]["manifest"], name="another")
                self.assertEqual(alice.post(root + "/releases", files={"bundle": ("skill.zip", sample)},
                                            data={"manifest": json.dumps(metadata), "publish_now": "true"}).status_code, 422)
                preview = alice.post(remote, data={"source":"mirror"}).json()
                self.assertEqual(alice.post(root + "/releases",
                    data={"manifest":json.dumps(preview["choices"][0]["manifest"]), "preview_token":preview["token"],
                          "publish_now":"true", "base_version":"1.0.0"}).status_code, 409)

                device = TestClient(app, base_url=ORIGIN)
                auth = device.post("/api/device/start", json={"name": "test terminal"}).json()
                self.assertEqual(bob.post("/api/device/approve", json={"code": auth["user_code"], "action": "approve"}).status_code, 200)
                granted = device.post("/api/device/token", json={"device_code": auth["device_code"]}).json()
                self.assertEqual(granted["status"], "approved")
                self.assertEqual(device.post("/api/device/token", json={"device_code": auth["device_code"]}).json()["status"], "expired")
                device.headers["Authorization"] = "Bearer " + granted["token"]
                self.assertEqual(device.get("/api/admin/tenants").status_code, 403)

                def publish(meta, payload):
                    archive = io.BytesIO()
                    with zipfile.ZipFile(archive, "w") as bundle:
                        for name, content in payload.items():
                            bundle.writestr(name, content)
                    res = alice.post(root + "/releases", files={"bundle": ("plugin.zip", archive.getvalue())},
                                     data={"manifest": json.dumps(meta), "release_notes": "更新词汇", "publish_now": "true"})
                    self.assertEqual(res.status_code, 200, res.text)
                    path = root + "/releases/" + meta["name"] + "/" + meta["version"]
                    row = next(row for row in bob.get(root + "/reviews").json()
                               if row["descriptor"]["manifest"] == meta)
                    action = {"decision": "publish", "note": "checked", "sha256": row["descriptor"]["sha256"]}
                    self.assertEqual(res.json()["status"], "published")
                    self.assertEqual(device.get(path + "/artifact").status_code, 200)
                    self.assertEqual(alice.post(path + "/review", json=action).status_code, 409)
                    self.assertEqual(bob.post(path + "/review", json=action).status_code, 403)
                    self.assertEqual(eve.get(path + "/artifact").status_code, 404)
                    return path, action

                self.assertEqual(alice.get(root + "/sources").json(), ["mirror"])
                base = {"schemaVersion": 1, "name": "glossary", "type": "skill",
                        "title": "团队术语", "description": "查询术语"}
                imported = alice.post(root + "/releases", data={
                    "source": "mirror", "publish_now": "true", "manifest": json.dumps({**base, "version": "0.9.0"}),
                })
                self.assertEqual(imported.status_code, 200, imported.text)
                imported_source = next(row["descriptor"]["source"] for row in bob.get(root + "/reviews").json() if row["descriptor"]["manifest"]["name"] == "glossary")
                self.assertEqual(imported_source["kind"], "git")
                self.assertEqual(len(imported_source["commit"]), 40)
                skill = "---\nname: glossary\ndescription: Team glossary\n---\n"
                publish({**base, "version": "1.0.0"}, {"SKILL.md": skill + "\nFirst version\n"})
                publish({**base, "version": "1.1.0"}, {"SKILL.md": skill + "\nSecond version\n"})

                def invoke(path, body=None, authenticated=True, binary=False):
                    result = device.get("/api" + path) if body is None else device.post("/api" + path, json=body)
                    if not result.is_success:
                        raise cli.ClientError(result.text)
                    return result.content if binary else result.json()

                user_home = directory / "home"
                user_home.mkdir()
                state = directory / "cli"
                cli_args = dict(tenant="data", agent="codex", scope="user", dry_run=False, yes=True)
                key = bob.get("/api/signing-key").json()["ed25519"]
                with (patch.object(cli, "api", invoke), patch.object(cli, "STATE", state),
                      patch.object(cli, "SERVER", ORIGIN), patch.object(Path, "home", return_value=user_home),
                      patch.dict(os.environ, {"AGPM_SIGNING_KEY": key})):
                    for version in ("1.0.0", "1.1.0"):
                        cli.install(SimpleNamespace(plugin=f"data/glossary@{version}", **cli_args))
                    target = user_home / ".agents/skills/glossary/SKILL.md"
                    self.assertIn("Second version", target.read_text())
                    cli.maintain(SimpleNamespace(plugin="data/glossary", action="rollback", **cli_args))
                    self.assertIn("First version", target.read_text())
                    cli.maintain(SimpleNamespace(plugin="data/glossary", action="verify", **cli_args))
                    target.write_text("edited")
                    with self.assertRaises(cli.ClientError):
                        cli.maintain(SimpleNamespace(plugin="data/glossary", action="uninstall", **cli_args))
                    self.assertEqual(target.read_text(), "edited")
                    target.write_text(skill + "\nFirst version\n")
                    cli.maintain(SimpleNamespace(plugin="data/glossary", action="uninstall", **cli_args))
                    self.assertFalse(target.exists())

                    # Exercise the stdio adapter with a signed fixture and a temporary project binding.
                    import platform
                    import sys
                    machine = {"aarch64": "arm64", "x86_64": "amd64"}.get(platform.machine(), platform.machine())
                    tag = platform.system().lower() + "-" + machine
                    manifest = {**base, "type": "mcp", "name": "local-demo", "version": "1.0.0",
                                "mcp": {"transport": "stdio", "executables": {tag: "bin/demo"}}}
                    manifest["inputs"] = [{"id": "token", "type": "secret", "label": "测试令牌", "required": True}]
                    manifest["mcp"]["env"] = {"DEMO_TOKEN": {"input": "token"}}
                    script = (f"#!{sys.executable}\nimport json, sys, os\n"
                              "assert os.environ['DEMO_TOKEN'] == 'test-secret'\n"
                              "msg = json.loads(sys.stdin.readline())\n"
                              "print(json.dumps({'jsonrpc':'2.0','id':msg['id'],"
                              "'result':{'protocolVersion':'2024-11-05'}}), flush=True)\n")
                    path, action = publish(manifest, {"bin/demo": script})
                    storage = {}

                    class MemoryKeyring:
                        def set_password(self, service, key, value):
                            storage[service, key] = value

                        def delete_password(self, service, key):
                            del storage[service, key]

                        def get_password(self, service, key):
                            return storage.get((service, key))

                    with (patch.object(cli.shutil, "which", return_value=launcher(state, "test-secret")),
                          patch.object(cli, "keyring_backend", return_value=MemoryKeyring()),
                          patch.object(cli.sys.stdin, "isatty", return_value=True),
                          patch.object(cli.getpass, "getpass", return_value="test-secret")):
                        cli.install(SimpleNamespace(plugin="data/local-demo", **{**cli_args, "agent": "codex,zcode"}))
                        from contextlib import redirect_stdout
                        with redirect_stdout(io.StringIO()) as output:
                            cli.maintain(SimpleNamespace(plugin="data/local-demo", action="inspect", **cli_args))
                        self.assertIn("[已隐藏]", output.getvalue())
                        self.assertNotIn("test-secret", output.getvalue())
                        cli.maintain(SimpleNamespace(plugin="data/local-demo", action="verify", **cli_args))
                        zcode_args = {**cli_args, "agent": "zcode"}
                        cli.maintain(SimpleNamespace(plugin="data/local-demo", action="verify", **zcode_args))
                    zcode_file = user_home / ".zcode/cli/config.json"
                    self.assertIn("local-demo", json.loads(zcode_file.read_text())["mcp"]["servers"])
                    self.assertNotIn("test-secret", zcode_file.read_text())
                    self.assertNotIn("test-secret", (state / "installations.json").read_text())
                    configuration = user_home / ".codex/config.toml"
                    self.assertIn("mcp_servers.local-demo", configuration.read_text())
                    self.assertNotIn("test-secret", configuration.read_text())
                    action["decision"] = "revoke"
                    self.assertEqual(bob.post(path + "/review", json=action).status_code, 200)
                    self.assertEqual(device.get(path + "/artifact").status_code, 404)
                    with patch.object(cli, "keyring_backend", return_value=MemoryKeyring()):
                        cli.maintain(SimpleNamespace(plugin="data/local-demo", action="uninstall", **cli_args))
                    self.assertEqual(len(storage), 1)
                    self.assertNotIn("mcp_servers.local-demo", configuration.read_text())

                def publish_session(browser):
                    terminal = TestClient(app, base_url=ORIGIN)
                    grant = terminal.post("/api/device/start", json={"name": "push fixture", "publish": True}).json()
                    details = browser.post("/api/device/approve", json={"code": grant["user_code"], "action": "inspect"})
                    self.assertTrue(details.json()["publish"])
                    approved = browser.post("/api/device/approve", json={"code": grant["user_code"], "action": "approve"})
                    self.assertEqual(approved.status_code, 200)
                    minted = terminal.post("/api/device/token", json={"device_code": grant["device_code"]}).json()
                    terminal.headers["Authorization"] = "Bearer " + minted["token"]
                    return terminal

                proposed = {**base, "version": "1.2.0"}
                manifest_file = directory / "plugin.json"
                manifest_file.write_text(json.dumps(proposed))
                archive_file = directory / "plugin.zip"
                with zipfile.ZipFile(archive_file, "w") as bundle:
                    bundle.writestr("SKILL.md", skill + "\nSubmitted by CLI\n")

                owner_terminal = publish_session(alice)
                other_terminal = publish_session(bob)
                cases = [(device, 403), (other_terminal, 403), (eve, 403)]
                for terminal, status in cases:
                    outcome = terminal.post(root + "/push", data={"manifest": json.dumps(proposed)},
                                            files={"bundle": ("plugin.zip", archive_file.read_bytes())})
                    self.assertEqual(outcome.status_code, status, outcome.text)
                self.assertEqual(bob.post(root + "/releases", data={"manifest": json.dumps(proposed)},
                                          files={"bundle": ("plugin.zip", archive_file.read_bytes())}).status_code, 403)

                def push_request(path, payload=None, content_type=None):
                    if payload is None:
                        response = owner_terminal.get("/api" + path)
                        if not response.is_success:
                            raise cli.ClientError(str(response.status_code))
                        return response.json()
                    result = owner_terminal.post("/api" + path, content=payload, headers={"Content-Type": content_type})
                    self.assertEqual(result.status_code, 200, result.text)
                    return result.json()

                args = SimpleNamespace(plugin="data/glossary@1.2.0", release_notes="更新词汇", manifest=manifest_file, bundle=archive_file)
                context = dict(intent="update", scope="team", revision=7, has_shares=True)
                with patch.object(cli, "api", return_value=context) as request:
                    with self.assertRaisesRegex(cli.ClientError, "--access team"):
                        cli.push(args)
                    request.assert_called_once()
                    args.access = "team"
                    request.side_effect = [context, dict(name="glossary", version="1.2.0", scope="team")]
                    cli.push(args)
                    self.assertIn(b'name="confirmed_scope"\r\n\r\nteam', request.call_args.args[1])

                with patch.object(cli, "api", push_request):
                    cli.push(SimpleNamespace(plugin="data/glossary@1.2.0", release_notes="更新词汇", manifest=manifest_file, bundle=archive_file))
                path = root + "/releases/glossary/1.2.0"
                approved = next(row for row in alice.get(root + "/reviews").json()
                                if row["descriptor"]["manifest"] == proposed)
                decision = {"decision": "publish", "note": "checked", "sha256": approved["descriptor"]["sha256"]}
                self.assertEqual(device.get(path + "/artifact").status_code, 404)
                # Existing submit-only credentials do not silently gain direct publish.
                self.assertEqual(bob.post(path + "/review", json=decision).status_code, 403)
                self.assertEqual(alice.post(path + "/review", json=decision).status_code, 200)
                self.assertEqual(device.get(path + "/artifact").status_code, 200)
                self.assertEqual(alice.get(root + "/plugins").json()[0]["manifest"]["version"], "1.2.0")

                # A later alphabetical name ranks first after its second unique installer.
                publish({**base, "name": "zeta", "version": "1.0.0"},
                                 {"SKILL.md": skill.replace("name: glossary", "name: zeta")})
                event = dict(name="zeta", version="1.0.0", stage="installed")
                for invalid in ("../bad", "a"*65, "two words", "bad;id"):
                    result = device.post(root + "/events", json=dict(event, id="a"*32, agent=invalid))
                    self.assertEqual(result.status_code, 422)
                for terminal, event_id, agent in ((device, "a"*32, "antigravity"), (owner_terminal, "b"*32, "dsh"),
                                                   (device, "c"*32, "codex")):
                    result = terminal.post(root + "/events", json=dict(event, id=event_id, agent=agent))
                    self.assertEqual(result.status_code, 200)
                agents = bob.get(root + "/metrics").json()["agents"]
                for agent in ("antigravity", "dsh"):
                    self.assertIn(dict(agent=agent, total=1), agents)
                listing = bob.get(root + "/plugins?order=popular").json()
                self.assertEqual([(item["manifest"]["name"], item["installs30d"]) for item in listing],
                                 [("zeta", 2), ("glossary", 1)])

                notes = root + "/plugins/glossary/comments"
                bad = alice.post(notes, json={"body": "    "})
                self.assertEqual(bad.status_code, 422)
                posted = alice.post(notes, json={"body": "<b>literal feedback</b>"})
                self.assertEqual(posted.status_code, 201)
                comment_id = posted.json()["id"]
                self.assertEqual(eve.get(notes).status_code, 404)
                self.assertEqual(bob.get(notes).json()["items"][0]["body"], "<b>literal feedback</b>")
                self.assertEqual(bob.get(root + "/plugins?q=术语").json()[0]["comments"], 1)
                self.assertEqual(owner_terminal.delete(f"{notes}/{comment_id}").status_code, 403)
                self.assertEqual(bob.delete(f"{notes}/{comment_id}").status_code, 200)
                self.assertEqual(alice.get(notes).json()["items"], [])

                from agpm import server
                from agpm.auth import Identity
                from urllib.parse import parse_qs, urlsplit
                from unittest.mock import AsyncMock

                adapter = SimpleNamespace(id="linuxdo", label="Linux DO",
                    authorization_url=lambda redirect, state: "https://provider.example/?state=" + state,
                    authenticate=AsyncMock(return_value=Identity("linuxdo", "17", "linuxdo:17", "bob")))
                with patch.dict(server.OAUTH, {"linuxdo": adapter}):
                    community = TestClient(app, base_url="https://127.0.0.1:8000")
                    start = community.get("/api/auth/linuxdo/start?device=true", follow_redirects=False)
                    self.assertEqual(start.status_code, 302)
                    state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
                    callback = "/api/auth/linuxdo/callback?code=fixture&state=" + state
                    self.assertEqual(TestClient(app).get(callback).status_code, 400)
                    landing = community.get(callback, follow_redirects=False)
                    self.assertEqual(landing.headers["location"], "/#device")
                    self.assertEqual(community.get("/api/me").json(),
                                     {"username": "linuxdo:17", "superAdmin": False, "tenants": []})
                    replay = community.get(callback, headers={"Cookie": "agpm_oauth_state=" + state})
                    self.assertEqual(replay.status_code, 400)
                    self.assertEqual(adapter.authenticate.await_count, 1)

                result = bob.get(root + "/metrics").json()
                self.assertEqual(result["users"], 2)
                self.assertEqual(eve.get(root + "/metrics").status_code, 404)
                self.assertEqual(bob.get("/").status_code, 200)
                self.assertNotIn("files", listing[0])
                self.assertEqual(bob.get(root + "/plugins/glossary/latest").json()["version"], "1.2.0")
                self.assertEqual(len(bob.get(root + "/plugins?limit=1&offset=1").json()), 1)
                with server.database() as db:
                    self.assertNotIn("artifact", server.release(db, "data", "glossary", "1.2.0").keys())

                change = root + "/plugins/glossary/owner"
                self.assertEqual(bob.put(change, json={"username": "bob"}).status_code, 403)
                self.assertEqual(alice.put(change, json={"username": "bob"}).status_code, 200)
                removal = {"username": "alice", "role": "remove"}
                self.assertEqual(bob.put(root + "/members", json=removal).status_code, 409)
                for item in alice.get("/api/me/resources").json():
                    if item["tenant"] == "data" and item["owned"]:
                        alice.put(root + "/plugins/" + item["manifest"]["name"] + "/owner", json={"username":"bob"}).raise_for_status()
                self.assertEqual(bob.put(root + "/members", json=removal).status_code, 200)
                self.assertTrue(bob.get(root + "/plugins?q=glossary").json()[0]["owned"])
                grant = "/api/admin/tenants/other/admins"
                body = {"username": "alice", "reason": "test recovery"}
                self.assertEqual(alice.post(grant, json=body).status_code, 403)
                self.assertEqual(bob.post(grant, json=body).status_code, 200)
                self.assertEqual(alice.get("/api/t/other/members").status_code, 200)

                headers = {"Content-Type": "application/json"}
                start = bob.post("/api/device/start", headers=headers, content=iter([b'{"name":', b'"test"}']))
                self.assertEqual(start.status_code, 200)
                codes = start.json()
                self.assertEqual(bob.post("/api/device/approve", json={
                    "action": "deny", "code": codes["user_code"]}).status_code, 200)
                self.assertEqual(device.post("/api/device/token", json={
                    "device_code": codes["device_code"]}).json()["status"], "denied")
                for data in [b" " * 65537, iter([b" " * 65536, b"{}"])]:
                    self.assertEqual(bob.post("/api/device/start", headers=headers, content=data).status_code, 413)
                sessions = bob.get("/api/sessions").json()
                session = next(x for x in sessions if x["label"] == "test terminal")
                url = "/api/sessions/" + session["id"]
                self.assertEqual(alice.delete(url).status_code, 404)
                self.assertEqual(bob.delete(url).status_code, 200)
                self.assertEqual(device.get("/api/me").status_code, 401)


if __name__ == "__main__":
    unittest.main()
