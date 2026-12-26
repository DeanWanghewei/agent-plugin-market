"""Authentication providers return verified identities. Market permissions live in the server."""
import base64
from dataclasses import dataclass, field
import hashlib
import hmac
import json
import os
import re
from urllib.parse import urlencode, urlsplit

import httpx

from .network import tailnet_origin


class CredentialsRejected(Exception):
    pass


class ProviderUnavailable(Exception):
    pass


@dataclass(frozen=True)
class Identity:
    provider: str
    subject: str
    handle: str
    label: str


@dataclass(frozen=True)
class LocalAccounts:
    accounts: dict
    id = "local"
    label = "本地试用账号"

    async def authenticate(self, username, password):
        expected = self.accounts.get(username)
        if expected is None or not hmac.compare_digest(expected.encode(), password.encode()):
            raise CredentialsRejected
        return Identity(self.id, username, username, username)


@dataclass(frozen=True)
class CompanySSO:
    host: str
    id = "sso"
    label = "公司 SSO"

    async def authenticate(self, username, password):
        async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
            try:
                response = await client.post(f"https://{self.host}/api/login",
                                             json={"username": username, "password": password})
                if response.status_code in (401, 403):
                    raise CredentialsRejected
                profile = response.raise_for_status().json()
                if profile.get("code") != "0":
                    raise CredentialsRejected
                result = profile["result"]
                subject = result["username"]
                if not valid_legacy_name(subject):
                    raise ValueError
                return Identity(self.id, subject, subject, str(result.get("cnName") or result.get("name") or subject)[:200])
            except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError):
                raise ProviderUnavailable from None


@dataclass(frozen=True)
class OAuthProvider:
    id: str
    label: str
    client_id: str
    client_secret: str = field(repr=False)
    authorize_url: str
    token_url: str
    user_url: str
    scope: str

    def authorization_url(self, redirect, state, **extra):
        return self.authorize_url + "?" + urlencode({
            "client_id": self.client_id, "redirect_uri": redirect, "state": state,
            "response_type": "code", "scope": self.scope, **extra,
        })

    async def authenticate(self, code, redirect):
        return await self._exchange({"code": code, "grant_type": "authorization_code", "redirect_uri": redirect},
                                    auth=(self.client_id, self.client_secret))

    async def _exchange(self, data, auth=None):
        async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
            try:
                token = await client.post(self.token_url, data=data, auth=auth, headers={"Accept": "application/json"})
                if token.status_code in (400, 401, 403):
                    raise CredentialsRejected
                payload = token.raise_for_status().json()
                # GitHub can return OAuth errors in an HTTP 200 response.
                if "error" in payload:
                    if payload["error"] in ("bad_verification_code", "invalid_grant", "access_denied"):
                        raise CredentialsRejected
                    raise ProviderUnavailable
                if not self.scope and payload.get("scope", "") != "":
                    # A previously authorized OAuth app may still have broader grants.
                    raise CredentialsRejected
                access_token = payload["access_token"]
                if not isinstance(access_token, str) or not re.fullmatch(r"[\x21-\x7e]+", access_token):
                    raise ValueError
                response = await client.get(self.user_url, headers={"Authorization": "Bearer " + access_token})
                if response.status_code == 401:
                    raise CredentialsRejected
                profile = response.raise_for_status().json()
                return self.identity_from_profile(profile)
            except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError):
                raise ProviderUnavailable from None

    def identity_from_profile(self, profile):
        raise NotImplementedError


class LinuxDO(OAuthProvider):
    def identity_from_profile(self, profile):
        raw_id = profile["id"]
        if type(raw_id) not in (int, str) or not re.fullmatch(r"[1-9][0-9]{0,29}", str(raw_id)):
            raise ValueError
        if profile.get("active") is not True:
            raise CredentialsRejected
        label = str(profile.get("name") or profile.get("username") or raw_id)[:200]
        return Identity(self.id, str(raw_id), f"{self.id}:{raw_id}", label)


class GitHub(OAuthProvider):
    def authorization_url(self, redirect, state, verifier):
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=")
        return super().authorization_url(redirect, state, code_challenge=challenge.decode("ascii"),
                                         code_challenge_method="S256")

    async def authenticate(self, code, redirect, verifier):
        if not isinstance(verifier, str) or not re.fullmatch(r"[A-Za-z0-9._~-]{43,128}", verifier):
            raise CredentialsRejected
        return await self._exchange({"client_id": self.client_id, "client_secret": self.client_secret,
                                     "code": code, "redirect_uri": redirect, "code_verifier": verifier})

    def identity_from_profile(self, profile):
        raw_id = profile["id"]
        if type(raw_id) is not int or not 0 < raw_id < 10**30:
            raise ValueError
        label = str(profile.get("name") or profile.get("login") or raw_id)[:200]
        return Identity(self.id, str(raw_id), f"{self.id}:{raw_id}", label)


def valid_legacy_name(name):
    return isinstance(name, str) and bool(re.fullmatch(r"[^:\x00-\x1f]{1,100}", name)) and name == name.strip()


def oauth_credentials(name, origin):
    client_id = os.getenv(f"AGPM_{name}_CLIENT_ID", "")
    secret = os.getenv(f"AGPM_{name}_CLIENT_SECRET", "")
    if client_id or secret:
        try:
            url = urlsplit(origin)
            if (not client_id.strip() or not secret.strip() or url.scheme != "https" or not url.hostname
                    or url.username is not None or url.port == 0 or origin != "https://" + url.netloc):
                raise ValueError
        except ValueError:
            raise RuntimeError(f"{name} requires client credentials and an HTTPS AGPM_ORIGIN") from None
    return client_id, secret


def providers(origin):
    passwords, oauth = {}, {}
    host = os.getenv("AGPM_SSO_HOST", "")
    if host:
        if not re.fullmatch(r"[a-zA-Z0-9.-]+(?::[0-9]{1,5})?", host):
            raise RuntimeError("AGPM_SSO_HOST must be a host name")
        passwords["sso"] = CompanySSO(host)
    dev = json.loads(os.getenv("AGPM_DEV_USERS", "{}"))
    if dev:
        if host or (origin not in ("http://127.0.0.1:8000", "http://localhost:8000") and not tailnet_origin(origin)):
            raise RuntimeError("Local accounts require localhost or an explicitly configured tailnet origin")
        if not isinstance(dev, dict) or any(not valid_legacy_name(k) or not isinstance(v, str) or not v for k, v in dev.items()):
            raise RuntimeError("Invalid development accounts")
        passwords["local"] = LocalAccounts(dev)
    client_id, secret = oauth_credentials("LINUXDO", origin)
    if client_id:
        # Only Linux DO's fixed server endpoints may receive credentials.
        base = {"primary": "https://connect.linux.do", "alternate": "https://connect.linuxdo.org"}.get(
            os.getenv("AGPM_LINUXDO_BACKCHANNEL", "primary"))
        if not base:
            raise RuntimeError("AGPM_LINUXDO_BACKCHANNEL must be primary or alternate")
        oauth["linuxdo"] = LinuxDO("linuxdo", "Linux DO", client_id, secret,
                                   "https://connect.linux.do/oauth2/authorize", base + "/oauth2/token",
                                   base + "/api/user", "user")
    client_id, secret = oauth_credentials("GITHUB", origin)
    if client_id:
        oauth["github"] = GitHub("github", "GitHub", client_id, secret,
                                 "https://github.com/login/oauth/authorize", "https://github.com/login/oauth/access_token",
                                 "https://api.github.com/user", "")
    return passwords, oauth
