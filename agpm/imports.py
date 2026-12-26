"""Read a release snapshot without checking out or running repository contents."""
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tempfile
from urllib.parse import urlsplit
import zipfile

from .package import (archive, canonical, DOCUMENTS, document_text, MAX_ARCHIVE, RESOURCE_TYPES,
                      validate_inputs, validate_name, skill_header, executables)
from .dsh_manifest import distributable, validate_dsh


def remote_snapshot(url, ref):
    parsed = urlsplit(url.strip().removesuffix("/"))
    hosts = {"github.com", "gitlab.com"}
    hosts.update(h.strip() for h in os.getenv("AGPM_GIT_HOSTS", "").split(",") if h.strip())
    if (parsed.scheme != "https" or parsed.netloc not in hosts or parsed.query or parsed.fragment
            or not re.fullmatch(r"(/[A-Za-z0-9_-][A-Za-z0-9._-]*){2,8}", parsed.path)):
        raise ValueError("请填写 GitHub、GitLab 或管理员允许的 HTTPS 仓库根地址，如 https://github.com/owner/repo。"
                         "路径需有 2 至 8 段，仅用英文字母、数字、下划线、连字符和非段首的点，不带查询参数或锚点。私有仓库请选择登记源。")
    repository = parsed.path.removesuffix(".git")
    branch = ref.strip() or "HEAD"
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9._/-]{0,180}", branch) or ".." in branch:
        raise ValueError("分支、标签或提交号最多 181 个字符，以英文字母、数字或下划线开头，还可用 . / -，不能含 ..，如 feature/v2。")
    remote = f"https://{parsed.netloc}{repository}.git"
    with tempfile.TemporaryDirectory() as directory:
        env = {"HOME": directory, "PATH": os.defpath, "GIT_TERMINAL_PROMPT": "0",
               "GIT_CONFIG_NOSYSTEM": "1", "GIT_ALLOW_PROTOCOL": "https", "GIT_LFS_SKIP_SMUDGE": "1"}

        def git(*args):
            # Limit each pack and archive file, including on servers without cgroups.
            command = ["/bin/sh", "-c", 'ulimit -f 131072; exec "$@"', "snapshot", "git",
                       "-c", "http.followRedirects=false", "-c", "http.version=HTTP/1.1",
                       "-c", "fetch.unpackLimit=1", *args]
            return subprocess.run(command, cwd=directory, env=env, check=True, timeout=120,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout

        git("init", "--bare", "--quiet")
        git("fetch", "--quiet", "--no-tags", "--depth=1", remote, branch)
        commit = git("rev-parse", "--verify", "FETCH_HEAD^{commit}").decode().strip()
        git("archive", "--format=zip", "--output=snapshot.zip", commit)
        with (Path(directory) / "snapshot.zip").open("rb") as stream:
            data = stream.read(MAX_ARCHIVE + 1)
    return data, {"kind": "remote", "name": remote, "commit": commit, "ref": ref.strip()}


def _manifest(data):
    if data and len(data) <= 65536:
        try:
            meta = json.loads(data)
            canonical(meta)
            if isinstance(meta, dict) and meta.get("type") in RESOURCE_TYPES:
                return meta
        except (ValueError, RecursionError):
            pass
    return {}


def folder_files(files, folder):
    prefix = folder + "/" if folder else ""
    # A DSH package owns its nested plugins and shared files. Always choose
    # the layout from the original archive, including when submitting a preview.
    if _manifest(files.get(prefix + "plugin.json")).get("type") == "dsh":
        return {key[len(prefix):]: value for key, value in files.items()
                if key.startswith(prefix) and distributable(key[len(prefix):])}
    nested = {key.rpartition("/")[0] + "/" for key in files
              if key.startswith(prefix) and "/" in key[len(prefix):]
              and key.rsplit("/", 1)[-1] in ("SKILL.md", "plugin.json")}
    return {key[len(prefix):]: value for key, value in files.items()
            if key.startswith(prefix) and not key.startswith(tuple(nested))}


def candidates(files):
    folders = sorted({key.rpartition("/")[0] for key in files
                      if key.rsplit("/", 1)[-1] in ("SKILL.md", "plugin.json")})
    if not folders:
        raise ValueError("未发现 SKILL.md 或 plugin.json，请检查仓库分支或 ZIP 文件")
    choices, dsh_roots = [], []
    for folder in folders:
        prefix = folder + "/" if folder else ""
        if prefix.startswith(tuple(dsh_roots)):
            continue
        meta = _manifest(files.get(prefix + "plugin.json"))
        if not meta:
            skill = files.get(prefix + "SKILL.md")
            if not skill:
                continue
            values = skill_header(skill)
            name, description = values["name"], values["description"]
            meta = {"schemaVersion": 1, "type": "skill", "name": name, "title": name,
                    "description": description if description not in ("|", ">") else "", "version": "1.0.0"}
        validate_inputs(meta)
        validate_name(meta.get("name"))
        if meta["type"] == "skill" and skill_header(files.get(prefix + "SKILL.md", b""))["name"] != meta["name"]:
            raise ValueError("SKILL.md 的 name 必须与清单名称一致")
        selected = folder_files(files, folder)
        if meta["type"] == "dsh":
            validate_dsh(meta, selected)
            # Nested manifests belong to this DSH resource, not separate import candidates.
            dsh_roots.append(prefix)
        if meta["type"] in DOCUMENTS:
            document_text(selected, meta["type"])
            paths = ["plugin.json", DOCUMENTS[meta["type"]]]
        else:
            paths = list(selected)
        choices.append({"folder": folder, "manifest": meta, "files": paths})
    if not choices:
        raise ValueError("请检查 plugin.json 的 JSON 格式及 type（" + "、".join(RESOURCE_TYPES) + "）")
    return choices


def select_folder(data, folder):
    files = archive(data)
    prefix = folder + "/" if folder else ""
    if prefix + "SKILL.md" not in files and prefix + "plugin.json" not in files:
        raise ValueError("插件目录无效")
    if any(_manifest(files.get(str(parent / "plugin.json"))).get("type") == "dsh"
           for parent in PurePosixPath(folder).parents):
        raise ValueError("请选择 DSH 组合包的根目录")
    return _pack(folder_files(files, folder), executables(data, prefix), prefix)


def sync_dsh_manifest(data, manifest, files):
    """Keep the downloaded ZIP reusable even after edits in the publication form."""
    current = canonical(manifest)
    if len(current) > 65536:
        raise ValueError("DSH 清单超过 64 KiB")
    if canonical(_manifest(files.get("plugin.json"))) == current:
        return data, files
    content = _pack({**files, "plugin.json": current}, executables(data))
    return content, archive(content)


def _pack(files, modes, prefix=""):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as bundle:
        for path, content in files.items():
            info = zipfile.ZipInfo(path)
            info.external_attr = (0o700 if prefix + path in modes else 0o600) << 16
            bundle.writestr(info, content, compress_type=zipfile.ZIP_DEFLATED)
    return output.getvalue()
