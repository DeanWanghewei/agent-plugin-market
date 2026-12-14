"""Read only the matching, checksummed executables from a trusted release directory."""
from hashlib import sha256
from pathlib import Path
import stat

TARGETS = ("darwin-arm64", "windows-amd64", "linux-amd64")


def filename(version, target):
    return f"agpm-{version}-{target}" + (".exe" if target == "windows-amd64" else "")


def matches_binary(data, target):
    if target == "darwin-arm64":
        return data.startswith(bytes.fromhex("cffaedfe0c000001"))
    if target == "linux-amd64":
        return data.startswith(b"\x7fELF\x02\x01") and data[18:20] == b"\x3e\0"
    if target == "windows-amd64" and data.startswith(b"MZ"):
        offset = int.from_bytes(data[60:64], "little")
        return data[offset:offset + 6] == b"PE\0\0\x64\x86"
    return False


def read_client(directory: Path, version, target):
    path = directory / filename(version, target)
    checksum = path.with_name(path.name + ".sha256")
    for file, limit in ((path, 128 * 1024 * 1024), (checksum, 256)):
        info = file.lstat()
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
            raise ValueError(f"Invalid release file: {file.name}")
    data = path.read_bytes()
    if not matches_binary(data, target) or checksum.read_bytes().strip() != sha256(data).hexdigest().encode():
        raise ValueError(f"Invalid executable or SHA-256: {path.name}")
    return data
