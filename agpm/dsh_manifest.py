"""Static checks shared by DSH import, publication and installation."""
from graphlib import CycleError, TopologicalSorter
import json
import re

from .package import ManifestFormatError, valid_version


PACKAGE = re.compile(r"(?:@[a-z0-9][a-z0-9._-]*/)?[a-z0-9][a-z0-9._-]*")
SERVICE = re.compile(r"[a-zA-Z][a-zA-Z0-9._-]{0,127}")
PLUGIN_FIELDS = {"name", "version", "path", "embedded", "requires", "optional"}


def distributable(path):
    """Exclude local configuration, caches, secrets and installed dependency trees."""
    parts = path.casefold().split("/")
    return (all(not p.startswith(".") and p not in ("node_modules", "__pycache__", "__macosx")
                for p in parts)
            and parts[-1] not in ("id_rsa", "id_ed25519")
            and not parts[-1].endswith((".pyc", ".pyo", ".key", ".pem", ".p12", ".pfx")))


def _strings(items, pattern=None):
    return (isinstance(items, list) and all(
        isinstance(s, str) and 0 < len(s) <= 214 and (not pattern or pattern.fullmatch(s)) for s in items
    ) and len(set(items)) == len(items))


def _package(plugin, files):
    base = "" if plugin["path"] == "." else plugin["path"] + "/"
    data = files.get(base + "package.json", b"")
    try:
        package = json.loads(data.decode("utf-8")) if len(data) <= 65536 else None
    except (ValueError, RecursionError):
        package = None
    if (not isinstance(package, dict) or package.get("name") != plugin["name"]
            or package.get("version") != plugin["version"]):
        raise ManifestFormatError("DSH 插件目录需要有效的 package.json，且名称和版本须与清单一致")
    if package.get("dependencies") or package.get("optionalDependencies"):
        raise ManifestFormatError("DSH 插件须预先打包运行依赖，安装时不会下载 npm 依赖")
    if plugin.get("embedded"):
        return
    settings = package.get("dsh")
    bundle = settings.get("bundle") if isinstance(settings, dict) else None
    patches = bundle.get("patch") if isinstance(bundle, dict) else None
    if isinstance(patches, str):
        patches = [patches]
    if not patches or not _strings(patches):
        raise ManifestFormatError("已注册的 DSH 插件须声明 dsh.bundle.patch")
    for patch in patches:
        # Only exact paths inside the validated ZIP can match. Never load plugin code.
        try:
            text = files.get(base + patch.removeprefix("./"), b"").decode("utf-8-sig")
        except UnicodeDecodeError:
            text = ""
        if not text.strip() or "\0" in text:
            raise ManifestFormatError("DSH 插件缺少有效的 UTF-8 patch 文件")
    exports = package.get("exports", {})
    if isinstance(exports, str):
        exports = {".": exports}
    if not isinstance(exports, dict):
        raise ManifestFormatError("请在 DSH 插件 package.json 的 exports 中声明入口路径")
    entries = [exports.get(".", package.get("main", "index.js"))]
    if "client" in settings:
        entries.append(exports.get("./client"))
    for entry in entries:
        if not isinstance(entry, str) or not files.get(base + entry.removeprefix("./")):
            raise ManifestFormatError("请检查 DSH 插件的宿主和客户端入口文件")


def registration_order(dsh):
    """Dependencies precede consumers. Embedded components ship as files only."""
    by_name = {p["name"]: p for p in dsh["plugins"]}
    graph = {name: p.get("requires", []) for name, p in by_name.items()}
    if any(dep not in by_name for dependencies in graph.values() for dep in dependencies):
        raise ManifestFormatError("DSH 必需依赖必须随包提供")
    try:
        return [by_name[n] for n in TopologicalSorter(graph).static_order() if not by_name[n].get("embedded")]
    except CycleError:
        raise ManifestFormatError("DSH 必需依赖存在循环") from None


def validate_dsh(manifest, files):
    dsh = manifest.get("dsh")
    if (not isinstance(dsh, dict) or dsh.keys() - {"plugins", "node", "python", "services", "files"}
            or manifest.get("inputs") or "mcp" in manifest or manifest.get("references")):
        raise ManifestFormatError("请检查 dsh 清单，DSH 插件不支持 inputs、mcp 或跨资源引用")
    if ("node" in dsh and (type(dsh["node"]) is not int or not 1 <= dsh["node"] <= 999)
            or "python" in dsh and (not isinstance(dsh["python"], str)
                                    or not re.fullmatch(r"[1-9]\d?\.(?:0|[1-9]\d?)", dsh["python"], re.ASCII))
            or not _strings(dsh.get("services", []), SERVICE)):
        raise ManifestFormatError("请检查 DSH 环境要求，node 填整数主版本，python 填主次版本，services 填服务名数组")
    if not all(distributable(p) for p in files):
        raise ManifestFormatError("DSH 归档不能包含隐藏路径、依赖目录、缓存或密钥文件")
    required = dsh.get("files", [])
    if not _strings(required) or any(path not in files for path in required):
        raise ManifestFormatError("dsh.files 需为不重复的相对路径数组，每个文件都须随包提供")
    plugins = dsh.get("plugins")
    if not isinstance(plugins, list) or not 1 <= len(plugins) <= 64:
        raise ManifestFormatError("dsh.plugins 需要 1 至 64 项")
    names, paths = set(), set()
    for plugin in plugins:
        if (not isinstance(plugin, dict) or plugin.keys() - PLUGIN_FIELDS
                or not _strings([plugin.get("name")], PACKAGE)
                or not valid_version(plugin.get("version"))
                or not isinstance(plugin.get("embedded", False), bool)):
            raise ManifestFormatError("请检查 DSH 插件字段、npm 包名、三段版本号和 embedded 布尔值")
        name, path = plugin["name"], plugin.get("path")
        if not plugin.get("embedded") and name.startswith("@deepseek-ai/"):
            raise ManifestFormatError("不能注册和 DSH 官方作用域同名的插件")
        if not isinstance(path, str) or (path != "." and not re.fullmatch(
                r"[a-zA-Z0-9_@-][a-zA-Z0-9._@-]*(?:/[a-zA-Z0-9_@-][a-zA-Z0-9._@-]*)*", path)):
            raise ManifestFormatError("DSH 插件 path 应为包内相对目录，根目录填 .")
        if name in names or path.casefold() in paths:
            raise ManifestFormatError("DSH 插件名和目录不可重复")
        names.add(name)
        paths.add(path.casefold())
        deps, optional = plugin.get("requires", []), plugin.get("optional", [])
        if (not _strings(deps, PACKAGE) or not _strings(optional, PACKAGE)
                or name in deps or name in optional or set(deps).intersection(optional)):
            raise ManifestFormatError("DSH 依赖须为有效的包名数组，不能重复或引用自身")
        _package(plugin, files)
    if not registration_order(dsh):
        raise ManifestFormatError("至少需要一个非内嵌的 DSH 插件")
