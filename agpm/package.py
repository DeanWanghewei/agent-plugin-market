"""Validate the format used by both the publisher and the installer."""
import hashlib
import io
import json
import re
import stat
import zipfile
from pathlib import PurePosixPath

SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")
VERSION = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\Z")
MAX_ARCHIVE = 32 * 1024 * 1024


def digest(data):
    return hashlib.sha256(data).hexdigest()


def canonical(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()


def archive(data):
    if len(data) > MAX_ARCHIVE:
        raise ValueError("压缩包超过 32 MiB")
    files, seen, total = {}, set(), 0
    with zipfile.ZipFile(io.BytesIO(data)) as bundle:
        entries = bundle.infolist()
        if not entries or len(entries) > 1500:
            raise ValueError("文件数量超出允许范围")
        for entry in entries:
            raw = entry.orig_filename.rstrip("/")
            path = PurePosixPath(raw)
            mode = stat.S_IFMT(entry.external_attr >> 16)
            if (not path.parts or raw != str(path) or len(path.parts) > 12
                    or any(part in (".", "..", ".git") for part in path.parts)
                    or re.search(r"[:\\\x00-\x1f]", raw) or path.is_absolute()
                    or mode not in (0, stat.S_IFREG, stat.S_IFDIR)
                    or raw.casefold() in seen):
                raise ValueError("压缩包包含不允许的文件路径")
            seen.add(raw.casefold())
            total += entry.file_size
            if total > 64 * 1024 * 1024 or entry.flag_bits & 1:
                raise ValueError("压缩包展开后过大或经过加密")
            if not entry.is_dir():
                files[raw] = bundle.read(entry)
    file_keys = {name.casefold() for name in files}
    for name in seen:
        if any(str(parent) in file_keys for parent in PurePosixPath(name).parents):
            raise ValueError("压缩包文件和目录冲突")
    return files


def validate_inputs(manifest):
    inputs = manifest.get("inputs", [])
    if not isinstance(inputs, list):
        raise ValueError("inputs 必须是数组")
    fields = {}
    for field in inputs:
        if not isinstance(field, dict):
            raise ValueError("输入项必须是对象")
        key, kind = field.get("id"), field.get("type")
        if (not isinstance(key, str) or not SLUG.fullmatch(key) or key in fields
                or kind not in ("string", "enum", "secret")):
            raise ValueError("输入项 ID 或类型无效")
        if (not isinstance(field.get("required", False), bool)
                or any(not isinstance(field.get(k, ""), str) for k in ("label", "help", "default"))):
            raise ValueError("输入项 required 须为布尔值，label、help 和 default 须为字符串")
        if kind == "secret" and "default" in field:
            raise ValueError("秘密字段不能声明默认值")
        if kind == "enum":
            choices = field.get("choices")
            if (not isinstance(choices, list) or not choices
                    or any(not isinstance(choice, dict) or not isinstance(choice.get("value"), str)
                           or not choice["value"] for choice in choices)):
                raise ValueError("枚举字段需要有效选项")
            if "default" in field and field["default"] not in [choice["value"] for choice in choices]:
                raise ValueError("枚举默认值必须在选项中")
        elif "choices" in field:
            raise ValueError("只有枚举字段可以声明选项")
        fields[key] = field
    return fields


def inspect_bundle(data, manifest):
    files = archive(data)
    if not isinstance(manifest, dict) or manifest.get("schemaVersion") != 1:
        raise ValueError("清单 schemaVersion 必须为 1")
    if (not SLUG.fullmatch(manifest["name"]) or len(manifest["name"]) > 64
            or not VERSION.fullmatch(manifest["version"]) or len(manifest["version"]) > 48):
        raise ValueError("名称需使用小写字母、数字和连字符，版本格式为 1.2.3")
    for key in ("title", "description"):
        if not isinstance(manifest[key], str) or not 1 <= len(manifest[key].strip()) <= 1000:
            raise ValueError(f"请填写 {key}")
    fields = validate_inputs(manifest)
    if manifest["type"] == "skill":
        skill = files.get("SKILL.md", b"").decode()
        front = skill.split("---", 2)
        if len(front) != 3 or front[0].strip() or not all(
            re.search(rf"(?m)^{key}:\s*\S", front[1]) for key in ("name", "description")
        ):
            raise ValueError("根目录 SKILL.md 需要 name 和 description")
        name = re.search(r"(?m)^name:\s*([^\r\n]+)", front[1])[1].strip().strip("\"'")
        if name != manifest["name"]:
            raise ValueError("SKILL.md 的 name 必须与清单名称一致")
    elif manifest["type"] == "mcp":
        mcp = manifest.get("mcp")
        if (not isinstance(mcp, dict) or mcp.get("transport") != "stdio"
                or not isinstance(mcp.get("executables"), dict) or not mcp["executables"]
                or not isinstance(mcp.get("env", {}), dict)):
            raise ValueError("试点仅支持包含预构建入口的 stdio MCP")
        if any(path not in files for path in mcp["executables"].values()):
            raise ValueError("MCP 入口必须存在于压缩包")
        for name, ref in mcp.get("env", {}).items():
            if (not re.fullmatch(r"[A-Z][A-Z0-9_]*", name) or name.startswith(("LD_", "DYLD_", "PYTHON"))
                    or name in ("PATH", "HOME", "AGPM_TOKEN") or ref["input"] not in fields):
                raise ValueError("变量名或输入引用无效")
    else:
        raise ValueError("插件类型必须为 skill 或 mcp")
    return files
