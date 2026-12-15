"""Run from a checkout with a complete CI wheel. No release or live data is used."""
import hashlib
import os
from pathlib import Path
import socket
import sys
import tempfile
import zipfile

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agpm import __version__
from agpm.native import TARGETS, filename
from deploy.supervisor import Supervisor, save


def check_downloads(origin, package):
    """The deployed server must serve the exact bundled clients without redirects."""
    with zipfile.ZipFile(package) as wheel, httpx.Client(
            base_url=origin, follow_redirects=False, trust_env=False, timeout=30) as client:
        info = client.get("/api/client").raise_for_status().json()
        assert info["available"] and info["version"] == __version__
        assert set(info["platforms"]) == set(TARGETS)
        paths = {"": f"agpm/agent-plugin-market-{__version__}.tgz"}
        for target in TARGETS:
            paths["/" + target] = "agpm/clients/" + filename(__version__, target)
        for suffix, path in paths.items():
            response = client.get("/api/client/download" + suffix)
            assert response.status_code == 200 and "location" not in response.headers
            assert response.content == wheel.read(path), path


def check(package):
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        key = Ed25519PrivateKey.generate().public_key().public_bytes_raw().hex()
        os.environ.update(AGPM_DATA=tmp+"/data", AGPM_UPDATE_DIR=tmp+"/releases",
                          AGPM_UPDATE_PUBLIC_KEY=key, AGPM_PORT=str(port), AGPM_SSO_HOST="",
                          AGPM_ORIGIN=f"http://127.0.0.1:{port}")
        w = Supervisor()
        data = package.read_bytes()
        info = dict(version=__version__, build=1, commit="a"*40, sha256=hashlib.sha256(data).hexdigest())

        def fetch_fixture(endpoint, limit, binary=False, *, digest=None):
            assert endpoint == "fixture" and binary and len(data) <= limit
            assert digest == info["sha256"]
            return data

        w.fetch = fetch_fixture
        old = w.prepare(info, "fixture")
        new = w.prepare(dict(info, build=2, commit="b"*40), "fixture")
        w.state.update(current=old, latest=new)
        save(w.path, w.state)
        try:
            w.start(old)
            assert w.healthy(old)
            signing = (w.data / "signing.key").read_bytes()
            w.switch(new)
            assert w.healthy(new)
            check_downloads(os.environ["AGPM_ORIGIN"], package)
            w.switch(old)
            assert w.healthy(old)
            check_downloads(os.environ["AGPM_ORIGIN"], package)
            assert signing == (w.data / "signing.key").read_bytes()
            assert not w.guard.exists()
            print("Installed release, restart, rollback and signing identity OK")
        finally:
            w.stop()
            w.lock.close()


if __name__ == "__main__":
    check(Path(sys.argv[1]))
