"""Build an npm-compatible archive from the client's explicit file list."""
import io
import json
from pathlib import Path
import tarfile


def build_client(root: Path, version: str) -> bytes:
    manifest = json.loads((root / "package.json").read_bytes())
    if manifest["version"] != version or manifest["name"] != "agent-plugin-market":
        raise ValueError("客户端版本与服务端不一致")
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w:gz") as archive:
        for name in ["package.json", *manifest["files"]]:
            path = (root / name).resolve()
            if not path.is_relative_to(root.resolve()) or not path.is_file():
                raise ValueError("客户端文件无效")
            info = tarfile.TarInfo("package/" + name)
            info.mode = 0o755 if name in manifest["bin"].values() else 0o644
            data = path.read_bytes()
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return output.getvalue()
