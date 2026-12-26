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
SLUG_RULE = "只用小写英文字母、数字和连字符（-），连字符不能在首尾或连续出现"
TEAM_HINT = f"团队标识最多 50 个字符，{SLUG_RULE}，如 data-analys。"
NAME_HINT = f"资源标识（name）最多 64 个字符，{SLUG_RULE}，如 code-review。"
VERSION_HINT = "版本号须用英文句点分隔三段数字，如 1.0.0。每段不能有前导零，最多 48 个字符。"
MAX_ARCHIVE = 32 * 1024 * 1024
COMPOSITES = ("agent", "workflow", "team")
DOCUMENTS = {kind: kind.upper() + ".md" for kind in ("role", "prompt", "rule", *COMPOSITES)}
RESOURCE_TYPES = ("skill", "mcp", "dsh", *DOCUMENTS)


def normalize_tags(values):
    if not isinstance(values, list) or len(values) > 10:
        raise ValueError("资源标签须为列表，最多 10 个")
    tags = {}
    for value in values:
        tag = value.strip() if isinstance(value, str) else ""
        if not 1 <= len(tag) <= 32 or not tag.isprintable() or any(c in tag for c in ",，、"):
            raise ValueError("每个标签须为 1 至 32 个可显示字符，不能含逗号或顿号")
        tags.setdefault(tag.casefold(), tag)
    return list(tags.values())


def valid_agent(value):
    return len(value) <= 64 and bool(SLUG.fullmatch(value))


def valid_version(value):
    return isinstance(value, str) and len(value) <= 48 and bool(VERSION.fullmatch(value))


def document_text(files, kind):
    filename = DOCUMENTS[kind]
    data = files.get(filename, b"")
    if not data or len(data) > 256 * 1024:
        raise ValueError(f"根目录需要非空的 {filename}，最大 256 KiB")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError(f"{filename} 必须使用 UTF-8 编码") from None
    if not text.strip() or "\x00" in text:
        raise ValueError(f"{filename} 需要有效的文本内容")
    return text


def document_bundle(manifest, text):
    """Export only the reviewed text and the final metadata."""
    filename = DOCUMENTS[manifest["type"]]
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr("plugin.json", canonical(manifest))
        bundle.writestr(filename, text.encode())
    return data.getvalue()


def validate_references(manifest):
    references = manifest.get("references", [])
    if not isinstance(references, list) or len(references) > 50:
        raise ValueError("references 必须为数组，最多引用 50 个资源")
    if references and manifest["type"] not in COMPOSITES:
        raise ValueError("只有智能体、工作流和智能体团队可引用资源")
    seen = {manifest["name"]}
    for ref in references:
        name, _, version = ref.partition("@") if isinstance(ref, str) else ("", "", "")
        if not SLUG.fullmatch(name) or len(name) > 64 or name in seen or not valid_version(version):
            raise ValueError("引用格式为 name@1.2.3，不能重复或引用自身")
        seen.add(name)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def canonical(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()


def executables(data, prefix=""):
    modes = set()
    with zipfile.ZipFile(io.BytesIO(data)) as bundle:
        for item in bundle.infolist():
            if item.is_dir():
                continue
            if item.create_system == 3 and item.external_attr >> 16 & stat.S_IXUSR:
                modes.add(item.filename)
            elif item.filename.startswith((prefix + "scripts/", prefix + "bin/")):
                with bundle.open(item) as stream:
                    if stream.read(2) == b"#!":
                        modes.add(item.filename)
    return modes


def skill_header(data):
    try:
        front = data.decode("utf-8-sig").split("---", 2)
    except UnicodeDecodeError:
        raise ValueError("SKILL.md 必须使用 UTF-8 编码") from None
    if len(front) != 3 or front[0].strip():
        raise ValueError("SKILL.md 缺少 frontmatter")
    fields = re.findall(r"^(name|description):[ \t]*([^\r\n]*)", front[1], re.M)
    values = {key: value.strip().strip("\"'") for key, value in fields}
    if len(fields) != 2 or not values.get("description") or not values.get("name"):
        raise ValueError("SKILL.md 需要唯一且非空的 name 和 description")
    return values


class ManifestFormatError(ValueError):
    """A field hint safe to display without echoing untrusted archive content."""


def validate_name(name):
    if not isinstance(name, str) or not SLUG.fullmatch(name) or len(name) > 64:
        raise ManifestFormatError(NAME_HINT)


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
    if manifest.get("type") == "skill" and inputs:
        raise ValueError("Skill 不支持运行时 inputs")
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
    validate_name(manifest.get("name"))
    if not valid_version(manifest.get("version")):
        raise ManifestFormatError(VERSION_HINT)
    for key, label in (("title", "显示名称"), ("description", "功能说明")):
        if not isinstance(manifest.get(key), str) or not 1 <= len(manifest[key].strip()) <= 1000:
            raise ManifestFormatError(f"请填写{label}（{key}），最多 1000 个字符，不能只填空格")
    fields = validate_inputs(manifest)
    if manifest["type"] == "skill":
        name = skill_header(files.get("SKILL.md", b""))["name"]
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
    elif manifest["type"] == "dsh":
        from .dsh_manifest import validate_dsh
        validate_dsh(manifest, files)
    elif manifest["type"] in DOCUMENTS:
        if fields or "mcp" in manifest:
            raise ValueError("文档资源不支持运行时输入或 MCP 配置")
        validate_references(manifest)
        document_text(files, manifest["type"])
    else:
        raise ValueError("资源类型必须为 " + "、".join(RESOURCE_TYPES))
    return files
