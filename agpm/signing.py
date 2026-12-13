"""Keep the signing identity stable across database migrations and restores."""
import os
from pathlib import Path
import stat
import tempfile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def load_signing_key(db, root):
    path = Path(os.environ.get("AGPM_SIGNING_KEY_FILE", root / "signing.key"))
    settings = dict(db.execute("SELECT key,value FROM settings WHERE key IN ('signing-key','signing-public')"))
    legacy = settings.get("signing-key")
    public = settings.get("signing-public")
    if not path.exists():
        if public or (not legacy and db.execute("SELECT 1 FROM releases WHERE signature<>'' LIMIT 1").fetchone()):
            raise RuntimeError("签名私钥丢失，请恢复原密钥")
        if not legacy and "AGPM_SIGNING_KEY_FILE" in os.environ:
            raise RuntimeError("指定的签名私钥不存在")
        raw = legacy or Ed25519PrivateKey.generate().private_bytes_raw()
        with tempfile.NamedTemporaryFile(dir=path.parent) as temp:
            temp.write(raw)
            temp.flush()
            os.fsync(temp.fileno())
            os.link(temp.name, path)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid():
        raise RuntimeError("签名私钥须为当前用户独占的普通文件，权限 0600 或 0400")
    raw = path.read_bytes()
    key = Ed25519PrivateKey.from_private_bytes(raw)
    identity = key.public_key().public_bytes_raw()
    if (legacy and legacy != raw) or (public and public != identity):
        raise RuntimeError("签名私钥与市场不匹配")
    db.execute("INSERT OR IGNORE INTO settings VALUES ('signing-public',?)", (identity,))
    if legacy:
        db.execute("PRAGMA secure_delete=ON")
        db.execute("DELETE FROM settings WHERE key='signing-key'")
    return key
