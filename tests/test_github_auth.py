"""Exercise both OAuth adapters without contacting either provider."""
import base64
import hashlib
import importlib.util
import os
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import httpx
from fastapi.testclient import TestClient

from agpm.auth import CredentialsRejected, ProviderUnavailable, providers


ORIGIN = "https://hub.test"
SETTINGS = dict(AGPM_ORIGIN=ORIGIN, AGPM_GITHUB_CLIENT_ID="gh-client", AGPM_GITHUB_CLIENT_SECRET="gh-test-secret",
                AGPM_LINUXDO_CLIENT_ID="ld-client", AGPM_LINUXDO_CLIENT_SECRET="ld-test-secret")
CALLBACK = ORIGIN + "/api/auth/github/callback"


def transport(handler):
    client = httpx.AsyncClient
    return patch("agpm.auth.httpx.AsyncClient", lambda **kw: client(transport=httpx.MockTransport(handler), **kw))


class GitHubAuth(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        with patch.dict(os.environ, SETTINGS, clear=True):
            self.github = providers(ORIGIN)[1]["github"]

    def test_configuration(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(providers(ORIGIN), ({}, {}))
            for name in ("AGPM_GITHUB_CLIENT_ID", "AGPM_GITHUB_CLIENT_SECRET"):
                with patch.dict(os.environ, {name: SETTINGS[name]}), self.assertRaises(RuntimeError):
                    providers(ORIGIN)
            for origin in ("http://hub.test", "https://", "https://user@hub.test", "https://hub.test/path"):
                with patch.dict(os.environ, SETTINGS), self.assertRaises(RuntimeError):
                    providers(origin)
        self.assertNotIn(SETTINGS["AGPM_GITHUB_CLIENT_SECRET"], repr(self.github))

    async def test_linuxdo_backchannel_is_fixed_and_does_not_move_browser_or_github(self):
        with patch.dict(os.environ, dict(SETTINGS, AGPM_LINUXDO_BACKCHANNEL="alternate"), clear=True):
            oauth = providers(ORIGIN)[1]
            self.assertEqual(oauth["github"], self.github)
            linuxdo = oauth["linuxdo"]
            self.assertEqual(linuxdo.authorize_url, "https://connect.linux.do/oauth2/authorize")
            for value in ("", "https://example.test", "other"):
                with patch.dict(os.environ, AGPM_LINUXDO_BACKCHANNEL=value), self.assertRaises(RuntimeError):
                    providers(ORIGIN)

        calls = []

        def respond(request):
            calls.append((request.method, str(request.url)))
            if request.method == "POST":
                return httpx.Response(200, json={"access_token": "fixture"})
            return httpx.Response(200, json={"id": 17, "active": True})

        with transport(respond):
            identity = await linuxdo.authenticate("code", ORIGIN + "/api/auth/linuxdo/callback")
        self.assertEqual(identity.handle, "linuxdo:17")
        self.assertEqual(calls, [("POST", "https://connect.linuxdo.org/oauth2/token"),
                                 ("GET", "https://connect.linuxdo.org/api/user")])
        calls.clear()

        def redirect(request):
            calls.append((request.method, str(request.url)))
            return httpx.Response(307, headers={"Location": "https://example.test/"})

        with transport(redirect), self.assertRaises(ProviderUnavailable):
            await linuxdo.authenticate("code", ORIGIN + "/api/auth/linuxdo/callback")
        self.assertEqual(calls, [("POST", "https://connect.linuxdo.org/oauth2/token")])

    def test_pkce_and_minimal_access(self):
        # RFC 7636 Appendix B.
        verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
        url = self.github.authorization_url(CALLBACK, "state", verifier)
        self.assertEqual(url.partition("?")[0], "https://github.com/login/oauth/authorize")
        self.assertEqual(parse_qs(urlsplit(url).query, keep_blank_values=True), {
            "client_id": ["gh-client"], "redirect_uri": [CALLBACK], "state": ["state"], "scope": [""],
            "response_type": ["code"], "code_challenge_method": ["S256"],
            "code_challenge": ["E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"]})

    async def test_rejected_exchange_never_requests_profile_or_reveals_errors(self):
        for body, error in (
            ({"error": "bad_verification_code", "error_description": "private"}, CredentialsRejected),
            ({"error": "incorrect_client_credentials"}, ProviderUnavailable),
            ({"access_token": "private", "scope": "repo,user"}, CredentialsRejected),
            ({"access_token": "private\r\n"}, ProviderUnavailable),
            ({"unexpected": "private"}, ProviderUnavailable),
        ):
            requests = []

            def fail(request):
                requests.append(request)
                return httpx.Response(200, json=body)

            with self.subTest(body=body), transport(fail), self.assertRaises(error) as exc:
                await self.github.authenticate("private-code", CALLBACK, "a" * 43)
            self.assertEqual(str(exc.exception), "")
            self.assertEqual(len(requests), 1)
        with transport(lambda _: self.fail("No verifier")), self.assertRaises(CredentialsRejected):
            await self.github.authenticate("code", CALLBACK, "")

    async def test_invalid_profiles(self):
        def exchange(request):
            if request.method == "POST":
                return httpx.Response(200, json={"access_token": "fixture"})
            return httpx.Response(200, json={"id": subject, "login": "admin"})

        for subject in (0, -1, True, "17", 1.5, None):
            with self.subTest(subject=subject), transport(exchange), self.assertRaises(ProviderUnavailable):
                await self.github.authenticate("code", CALLBACK, "a" * 43)


class OAuthFlow(unittest.TestCase):
    def test_matching_ids_and_names_do_not_merge_accounts_or_grant_admin(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with patch.dict(os.environ, dict(SETTINGS, AGPM_DATA=tmp.name, AGPM_SUPER_ADMINS="admin"), clear=True):
            spec = importlib.util.find_spec("agpm.server")
            server = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(server)

        def respond(request):
            self.assertFalse(request.url.query)
            if request.method == "POST":
                form = parse_qs(request.content.decode())
                self.assertEqual(request.headers["accept"], "application/json")
                self.assertEqual(form["redirect_uri"], [ORIGIN + f"/api/auth/{provider}/callback"])
                self.assertEqual(form["code"], ["fixture"])
                if provider == "github":
                    self.assertEqual(str(request.url), "https://github.com/login/oauth/access_token")
                    self.assertNotIn("authorization", request.headers)
                    self.assertEqual(form["client_id"], ["gh-client"])
                    self.assertEqual(form["client_secret"], ["gh-test-secret"])
                    verifier, = form["code_verifier"]
                    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
                    self.assertEqual(query["code_challenge"], [challenge.decode()])
                    if login == "admin":
                        return httpx.Response(200, json={"access_token": "fixture-token", "scope": ""})
                else:
                    self.assertEqual(str(request.url), "https://connect.linux.do/oauth2/token")
                    self.assertEqual(request.headers["authorization"],
                                     "Basic " + base64.b64encode(b"ld-client:ld-test-secret").decode())
                    self.assertNotIn("client_secret", form)
                return httpx.Response(200, json={"access_token": "fixture-token"})
            self.assertEqual(request.headers["authorization"], "Bearer fixture-token")
            if provider == "github":
                self.assertEqual(str(request.url), "https://api.github.com/user")
                return httpx.Response(200, json={"id": 17, "login": login, "name": None})
            self.assertEqual(str(request.url), "https://connect.linux.do/api/user")
            return httpx.Response(200, json={"id": 17, "username": login, "active": True})

        with TestClient(server.app, base_url=ORIGIN, follow_redirects=False) as web, transport(respond):
            listing = web.get("/api/auth/providers").json()
            self.assertEqual(listing, [{"id": "linuxdo", "label": "Linux DO", "method": "oauth"},
                                       {"id": "github", "label": "GitHub", "method": "oauth"}])
            for provider, login in (("github", "admin"), ("linuxdo", "admin"), ("github", "renamed")):
                path = "/api/auth/" + provider
                start = web.get(path + "/start?device=true")
                query = parse_qs(urlsplit(start.headers["location"]).query)
                landing = web.get(path + "/callback", params={"state": query["state"][0], "code": "fixture"})
                self.assertEqual(landing.status_code, 303)
                self.assertEqual(landing.headers["location"], "/#device")
                self.assertEqual(web.get("/api/me").json(),
                                 {"username": provider + ":17", "superAdmin": False, "tenants": []})
                self.assertNotIn("fixture-token", landing.headers["set-cookie"])
        with server.database() as db:
            self.assertEqual(dict(db.execute("SELECT name,label FROM users")),
                             {"github:17": "renamed", "linuxdo:17": "admin"})
