"""Two entry points share accounts and artifacts, but not login credentials."""
import importlib.util
import json
import os
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from fastapi.testclient import TestClient

from agpm.auth import Identity
from agpm.package import digest


class AuthRealm(unittest.TestCase):
    def setUp(self):
        data = tempfile.TemporaryDirectory()
        self.addCleanup(data.cleanup)
        self.directory = data.name
        self.internal = self.entry()
        self.public = self.entry("public")

    def entry(self, realm=None):
        origin = "https://public.example" if realm else "https://internal.example"
        env = dict(AGPM_DATA=self.directory, AGPM_ORIGIN=origin, AGPM_SUPER_ADMINS="github:17")
        if realm is not None:
            env["AGPM_AUTH_REALM"] = realm
        with patch.dict(os.environ, env, clear=True):
            spec = importlib.util.find_spec("agpm.server")
            server = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(server)
        for provider in ("github", "linuxdo"):
            server.OAUTH[provider] = SimpleNamespace(
                authorization_url=Mock(return_value="https://provider.example/"),
                authenticate=AsyncMock(return_value=Identity(provider, "17", provider + ":17", "User")))
        client = TestClient(server.app, base_url=origin, headers={"Origin": origin}, follow_redirects=False)
        self.addCleanup(client.close)
        return SimpleNamespace(server=server, client=client)

    def login(self, entry):
        client = entry.client
        self.assertEqual(client.get("/api/auth/github/start").status_code, 302)
        state = client.cookies["agpm_oauth_state"]
        response = client.get("/api/auth/github/callback", params={"state": state, "code": "fixture"})
        self.assertEqual(response.status_code, 303)
        return client.cookies["agpm_session"]

    def test_validation_and_legacy_compatibility(self):
        for invalid in ("", " ", ".", "x:y", "x\n", "x" * 65):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(RuntimeError, "AGPM_AUTH_REALM"):
                self.entry(invalid)
        token = self.login(self.internal)
        self.assertEqual(self.internal.server.token_hash(token), digest(token.encode()))
        self.entry().client.get("/api/me", headers={"Authorization": "Bearer " + token}).raise_for_status()
        token = self.login(self.public)
        headers = {"Authorization": "Bearer " + token}
        self.entry("public").client.get("/api/me", headers=headers).raise_for_status()
        self.assertEqual(self.entry("another").client.get("/api/me", headers=headers).status_code, 401)

    def test_cookie_bearer_device_code_logout_and_revocation(self):
        for entry in (self.internal, self.public):
            self.login(entry)
        for source, other in ((self.internal, self.public), (self.public, self.internal)):
            client, foreign = source.client, other.client
            cookie = {"Cookie": "agpm_session=" + client.cookies["agpm_session"]}
            self.assertEqual(foreign.get("/api/me", headers=cookie).status_code, 401)
            code = client.post("/api/device/start", json={"name": source.server.ORIGIN}).json()
            approval = dict(code=code["user_code"], action="approve", loopback=True)
            self.assertEqual(foreign.post("/api/device/approve", json=approval).status_code, 404)
            approval_result = client.post("/api/device/approve", json=approval).raise_for_status().json()
            grant = dict(device_code=code["device_code"], proof=approval_result["proof"])
            self.assertEqual(foreign.post("/api/device/token", json=grant).json(), {"status": "expired"})
            token = client.post("/api/device/token", json=grant).json()["token"]
            bearer = {"Authorization": "Bearer " + token}
            self.assertEqual(foreign.get("/api/me", headers=bearer).status_code, 401)
            self.entry(other.server.AUTH_REALM).client.post("/api/logout", headers=bearer).raise_for_status()
            client.get("/api/me", headers=bearer).raise_for_status()

        for source, other in ((self.internal, self.public), (self.public, self.internal)):
            session, = source.client.get("/api/sessions").json()
            self.assertEqual(session["label"], source.server.ORIGIN)
            self.assertRegex(session["id"], r"^[a-f0-9]{64}$")
            path = "/api/sessions/"
            for key in (session["id"], source.server.AUTH_PREFIX + session["id"]):
                self.assertEqual(other.client.delete(path + key).status_code, 404)
            source.client.delete(path + session["id"]).raise_for_status()

    def test_state_is_bound_to_entry_provider_and_verifier(self):
        client = self.public.client
        start = client.get("/api/auth/github/start?device=true")
        state, verifier = client.cookies["agpm_oauth_state"], client.cookies["agpm_github_verifier"]
        self.assertNotEqual(state, verifier)
        self.assertNotIn(verifier, start.headers["location"])
        cookie = next(v for v in start.headers.get_list("set-cookie") if "agpm_github_verifier=" in v)
        for flag in ("HttpOnly", "Secure", "Max-Age=300", "Path=/api/auth/github/", "SameSite=lax"):
            self.assertIn(flag, cookie)
        with self.public.server.database() as db:
            stored, = db.execute("SELECT hash FROM oauth_states").fetchone()
            self.assertNotIn(verifier, stored)
            self.assertNotIn(state, stored)
        path = "/api/auth/github/callback?code=fixture&state=" + state
        state_cookie = "agpm_oauth_state=" + state
        both = {"Cookie": state_cookie + "; agpm_github_verifier=" + verifier}
        self.assertEqual(self.internal.client.get(path, headers=both).status_code, 400)
        self.assertEqual(client.get(path.replace("github", "linuxdo")).status_code, 400)
        for bad in ("", "x", "x" * 43):
            headers = {"Cookie": state_cookie + "; agpm_github_verifier=" + bad}
            self.assertEqual(client.get(path, headers=headers).status_code, 400)
        adapter = self.public.server.OAUTH["github"]
        adapter.authenticate.assert_not_awaited()
        response = client.get(path)
        self.assertEqual(response.headers["location"], "/#device")
        self.assertNotIn("agpm_github_verifier", client.cookies)
        self.assertNotIn("agpm_oauth_state", client.cookies)
        self.assertEqual(client.get(path, headers=both).status_code, 400)
        redirect = self.public.server.ORIGIN + "/api/auth/github/callback"
        adapter.authorization_url.assert_called_once_with(redirect, state, verifier)
        adapter.authenticate.assert_awaited_once_with("fixture", redirect, verifier)

    def test_share_and_resume_tokens_stay_at_issuing_entry(self):
        self.login(self.internal)
        self.login(self.public)
        client = self.internal.client
        client.post("/api/admin/tenants", json=dict(id="team", label="Team", admin="github:17")).raise_for_status()
        root = "/api/t/team"
        meta = dict(name="story", type="role", schemaVersion=1, title="Story", description="Sample", version="1.0.0")
        client.post(root + "/v2/releases", data=dict(manifest=json.dumps(meta), document="Body", intent="create",
                                                     scope="team", publish_now="true")).raise_for_status()
        link = client.post(root + "/plugins/story/links", json={"revision": 1}).raise_for_status().json()
        request = {"token": link["token"]}
        client.post("/api/share/resume", json=request).raise_for_status()
        foreign = self.public.client
        self.assertEqual(foreign.post("/api/share/preview", json=request).status_code, 404)
        cookie = {"Cookie": "agpm_session=" + foreign.cookies["agpm_session"]
                  + "; share_resume=" + client.cookies["share_resume"]}
        self.assertEqual(foreign.post("/api/share/preview", json={}, headers=cookie).status_code, 404)
        client.post("/api/share/preview", json={}).raise_for_status()
