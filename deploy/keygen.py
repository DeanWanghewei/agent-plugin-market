"""Run offline. The only stdout value is the release verification key."""
from pathlib import Path
import os
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

path = Path.home() / ".agent-hub-release-key"
key = Ed25519PrivateKey.generate()
with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as stream:
    stream.write(key.private_bytes_raw().hex())
print(key.public_key().public_bytes_raw().hex())
