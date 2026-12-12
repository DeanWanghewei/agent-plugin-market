"""Explicit opt-in for HTTP over an encrypted tailnet."""
from ipaddress import IPv4Address, IPv4Network
import os
from urllib.parse import urlsplit


def tailnet_origin(origin, enabled=None):
    if not origin or enabled is False or (enabled is None and origin != os.getenv("AGPM_TAILNET_ORIGIN")):
        return False
    try:
        url = urlsplit(origin)
        address = IPv4Address(url.hostname)
        port = f":{url.port}" if url.port else ""
        return address in IPv4Network("100.64.0.0/10") and origin == f"http://{address}{port}"
    except (ValueError, TypeError):
        return False
