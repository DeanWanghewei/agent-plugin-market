"""Authentication providers return verified identities. Market permissions live in the server."""
from dataclasses import dataclass
import hmac
import json
import os
import re
from urllib.parse import urlencode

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
    client_secret: str
    authorize_url: str
    token_url: str
    user_url: str
    scope: str

    def authorization_url(self, redirect, state):
        return self.authorize_url + "?" + urlencode({
            "client_id": self.client_id, "redirect_uri": redirect, "state": state,
            "response_type": "code", "scope": self.scope,
        })

    async def authenticate(self, code, redirect):
        async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
            try:
                token = await client.post(self.token_url, data={
                    "code": code, "grant_type": "authorization_code", "redirect_uri": redirect,
                }, auth=(self.client_id, self.client_secret), headers={"Accept": "application/json"})
                if token.status_code in (400, 401, 403):
                    raise CredentialsRejected
                access_token = token.raise_for_status().json()["access_token"]
                if not isinstance(access_token, str) or not re.fullmatch(r"[\x21-\x7e]+", access_token):
                    raise ValueError
                response = await client.get(self.user_url, headers={"Authorization": "Bearer " + access_token})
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


def valid_legacy_name(name):
    return isinstance(name, str) and bool(re.fullmatch(r"[^:\x00-\x1f]{1,100}", name)) and name == name.strip()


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
    client_id = os.getenv("AGPM_LINUXDO_CLIENT_ID", "")
    secret = os.getenv("AGPM_LINUXDO_CLIENT_SECRET", "")
    if client_id or secret:
        if not client_id or not secret or not origin.startswith("https://"):
            raise RuntimeError("Linux DO requires client credentials and an HTTPS AGPM_ORIGIN")
        base = "https://connect.linux.do"
        oauth["linuxdo"] = LinuxDO("linuxdo", "Linux DO", client_id, secret,
                                         base + "/oauth2/authorize", base + "/oauth2/token",
                                         base + "/api/user", "user")
    return passwords, oauth
