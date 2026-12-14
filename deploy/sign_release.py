"""CI only. Sign exact build metadata using a dedicated release key."""
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

wheel, = Path("dist").glob("agent_hub_market-*.whl")
key = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(os.environ.pop("RELEASE_KEY")))
commit = os.environ["GITHUB_SHA"]
info = dict(repo=os.environ["GITHUB_REPOSITORY"], commit=commit, build=int(os.environ["GITHUB_RUN_NUMBER"]),
            version=wheel.name.split("-")[1], sha256=hashlib.sha256(wheel.read_bytes()).hexdigest(),
            notes=subprocess.check_output(["git", "log", "-1", "--format=%s", commit], text=True).strip()[:4000])
raw = json.dumps(info).encode()
Path("dist/release.json").write_text(json.dumps(dict(payload=base64.b64encode(raw).decode(),
                                                   signature=base64.b64encode(key.sign(raw)).decode())))
