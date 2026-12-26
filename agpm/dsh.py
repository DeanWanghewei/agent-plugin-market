"""Register complete, signed DSH releases without editing native configuration."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import uuid

from . import cli
from .dsh_manifest import registration_order, validate_dsh
from .package import archive, digest, executables, inspect_bundle


def profile_dir(profile):
    home = Path(os.environ.get("DSH_HOME") or Path.home() / ".dsh")
    if not home.is_absolute() or ".." in home.parts:
        raise cli.ClientError("DSH_HOME 须为绝对目录")
    return home / "profiles" / profile


def matches(entry, profile):
    if entry["kind"] != "dsh":
        return profile is None
    return (profile == entry["profile"] and str(profile_dir(profile)) == entry["profile_dir"])


def profile_lock(profile):
    # Independent AGPM_STATE_DIRs can target the same native profile.
    path = profile.parent / f".agpm-{profile.name}.lock"
    cli.validate_path(path)
    return cli.lock(path)


def executable(profile):
    path = os.getenv("AGPM_DSH_BIN")
    if not path and profile == "desktop" and sys.platform == "darwin":
        app = "/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh"
        if Path(app).is_file():
            path = app
    path = path or shutil.which("dsh")
    if not path or not os.path.isabs(path) or not os.access(path, os.X_OK) or not Path(path).is_file():
        raise cli.ClientError("缺少 DSH 命令，请用 AGPM_DSH_BIN 指定可信 dsh 的绝对路径")
    return path


def environment():
    # Never pass market credentials, NODE_OPTIONS, Python paths or npm tokens to subprocesses.
    keys = ("HOME", "PATH", "USER", "LANG", "TMPDIR", "TMP", "TEMP", "USERPROFILE", "SYSTEMROOT",
            "LOCALAPPDATA", "APPDATA", "PATHEXT", "XDG_CACHE_HOME", "XDG_DATA_HOME", "PNPM_HOME")
    return {key: os.environ[key] for key in keys if key in os.environ}


def check_runtime(spec):
    for key, command in (("node", "node"), ("python", "python3")):
        if key not in spec:
            continue
        minimum = str(spec[key])
        try:
            result = subprocess.run([command, "--version"], env=environment(), timeout=10,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired):
            raise cli.ClientError(f"无法检查 {command}，需要 {minimum} 或以上版本") from None
        match = re.match(rb"(?:Python |v)([0-9]+)\.([0-9]+)", result.stdout)
        if result.returncode or not match or tuple(map(int, match.groups())) < tuple(map(int, minimum.split("."))):
            raise cli.ClientError(f"需要 {command} {minimum} 或以上版本")


def native(profile, action, args):
    options = (["--offline", "--ignore-scripts"] if action == "add" else
               ["--config.offline=true", "--config.ignore-scripts=true"])
    command = [executable(profile.name), "plugin", "--profile", profile.name, action, "-w", *options, *args]
    try:
        subprocess.run(command, check=True, timeout=180, cwd=cli.STATE,
                       env={**environment(), "DSH_HOME": str(profile.parent.parent)},
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (subprocess.SubprocessError, OSError):
        raise cli.ClientError(f"DSH {action} 失败，请核对 {profile.name} 配置、pnpm 与插件兼容性") from None


def links(entry):
    if not entry:
        return {}
    return {p["name"]: Path(entry["path"]) / p["path"] for p in registration_order(entry["dsh"])}


def registrations(profile, expected, other=None, *, cleanup=False):
    """Return owned deviations to repair. Never take over an unrelated dependency or link."""
    manifest = profile / "package.json"
    cli.validate_path(manifest)
    if profile.name == "desktop" and not manifest.is_file():
        raise cli.ClientError("请先打开 DSH Desktop 初始化 desktop 配置，再完全退出应用")
    doc = cli.read_json(manifest, {})
    try:
        deps = doc.get("dependencies", {})
        bundles = doc.get("dsh", {}).get("profile", {}).get("bundles", [])
        if not isinstance(deps, dict) or not isinstance(bundles, list):
            raise ValueError
        reserved = set().union(*(doc.get(k, {}) for k in ("devDependencies", "optionalDependencies", "peerDependencies")))
    except (ValueError, TypeError, AttributeError):
        raise cli.ClientError("DSH 配置格式无效") from None
    changes = []
    for name in dict.fromkeys([*expected, *(other or {})]):
        node = profile / "node_modules" / name
        cli.validate_path(node.parent)
        wanted = expected.get(name)
        actual = None
        if name in deps and isinstance(deps[name], str) and deps[name].startswith("link:"):
            raw = Path(deps[name][5:])
            actual = Path(os.path.abspath(profile / raw))
        target = node.resolve() if cli.is_link(node) else None
        occupied = name in deps or name in bundles or node.exists() or cli.is_link(node)
        if name not in reserved:
            # Some Desktop pnpm versions drop the dependency but retain its link.
            # Remove only stale links to this transaction's release.
            if (cleanup and target and target in (wanted, other.get(name))
                    and name not in deps and name not in bundles):
                if node.is_symlink():
                    node.unlink()
                else:
                    node.rmdir()  # Windows directory junction
                occupied = False
            if not occupied and wanted is None:
                continue
            if (wanted and actual == target == wanted and bundles.count(name) == 1):
                continue
            if other is not None:
                allowed = {p for p in (wanted, other.get(name)) if p}
                if (not occupied or (actual in allowed and (target in allowed or not node.exists()
                                                           and not cli.is_link(node)))):
                    changes.append(name)
                    continue
        raise cli.ClientError(f"DSH 注册缺失、被修改或存在同名冲突 · {profile.name} · {name}")
    return changes


def switch(profile, old, new):
    before, after = links(old), links(new)
    changes = registrations(profile, after, before, cleanup=True)
    add = ["link:" + str(path) for name, path in after.items() if name in changes]
    if add:
        native(profile, "add", add)
    remove = [name for name in reversed(before) if name not in after and name in changes]
    if remove:
        registrations(profile, after, before)
        native(profile, "remove", remove)
    if registrations(profile, after, before, cleanup=True):
        raise cli.ClientError("DSH 返回成功但未完成全部原生注册变更")


def verify_files(entry):
    if entry and not cli.files_match(Path(entry["path"]), entry["files"]):
        raise cli.ClientError("DSH 目录不存在或内容有本地修改，请检查后再操作")


def describe(entry):
    spec = entry["dsh"]
    print(f"{entry['origin']} · {entry['tenant']}/{entry['name']}@{entry['version']} · {entry['profile_dir']}")
    print(f"DSH 运行目录 · {entry['path']}")
    print("来源", json.dumps(entry["source"], ensure_ascii=False))
    print("SHA-256", entry["digest"])
    print("声明权限", json.dumps(entry["permissions"], ensure_ascii=False))
    for plugin in spec["plugins"]:
        print("内嵌" if plugin.get("embedded") else "注册", plugin["name"] + "@" + plugin["version"])
        for key, label in (("requires", "依赖"), ("optional", "可选，不自动安装")):
            if plugin.get(key):
                print("  " + label, "、".join(plugin[key]))
    if spec.get("services"):
        print("在 DSH 中核对宿主服务", "、".join(spec["services"]))
    for key in ("node", "python"):
        if key in spec:
            print(key, ">=", spec[key])
    print("插件可能以宿主权限执行代码。请核对来源，保存工作并退出目标 DSH 后再变更。")


def journal(handle):
    path = cli.STATE / "dsh" / handle / "pending.json"
    cli.validate_path(path)
    return path


def validate_record(handle, entry):
    """Do not trust a journal copied from another profile, origin or state directory."""
    error = cli.ClientError("DSH 恢复信息与目标或制品不符")
    try:
        profile = entry["profile"]
        sha = entry["digest"]
        if (profile not in ("desktop", "web") or not re.fullmatch(r"[0-9a-f]{64}", sha)
                or entry["origin"] != cli.SERVER or entry["kind"] != "dsh" or entry["agent"] != "dsh"
                or entry["scope"] != "user" or not matches(entry, profile)
                or cli.binding_id(entry["tenant"], entry["name"], "dsh", profile_dir(profile)) != handle
                or entry["path"] != str(journal(handle).parent / sha)
                or entry["bundle"] != str(cli.STATE / "archives" / (sha + ".zip"))):
            raise error
        path = Path(entry["bundle"])
        cli.validate_path(path)
        data = path.read_bytes()
        if digest(data) != sha:
            raise error
        files = archive(data)
        validate_dsh(entry, files)
        if entry["files"] != {k: digest(v) for k, v in files.items()}:
            raise error
    except (KeyError, TypeError, AttributeError, ValueError, OSError):
        raise error from None


def uninstall_pending(args, index):
    # A first install or a committed uninstall can leave a journal but no index entry.
    name, version = cli.coordinates(args.plugin, args.tenant)
    profile = profile_dir(args.dsh_profile)
    handle = cli.binding_id(args.tenant, name, "dsh", profile)
    if (handle in index or args.agent != "dsh" or args.scope not in (None, "user")
            or version or not journal(handle).is_file()):
        raise cli.ClientError("未找到匹配的 DSH 安装或恢复记录，请核对团队和配置并省略版本号")
    if args.yes or cli.confirm(f"确认清理 {args.tenant}/{name} 在 {profile} 的中断安装？"):
        with profile_lock(profile):
            recover(index, handle)
        print("已清理中断的 DSH 安装")


def discard(handle, obsolete, active):
    if not obsolete or active and active["path"] == obsolete["path"]:
        return
    path = Path(obsolete["path"])
    if path != journal(handle).parent / obsolete["digest"]:
        raise cli.ClientError("DSH 安装目录与记录不符")
    cli.validate_path(path)
    if path.exists():
        verify_files(obsolete)
        shutil.rmtree(path)


def recover(index, handle):
    """The atomic index write is the commit point. Undo only our own links."""
    if not journal(handle).is_file():
        return
    record = cli.read_json(journal(handle), None)
    if not isinstance(record, dict) or record.keys() != {"before", "after"}:
        raise cli.ClientError("DSH 恢复记录无效")
    active = index.get(handle)
    before, after = record["before"], record["after"]
    if active not in (before, after) or before == after:
        raise cli.ClientError("DSH 恢复记录冲突，请先检查本机安装")
    other = before if active == after else after
    for entry in (before, after):
        if entry is not None:
            validate_record(handle, entry)
    profile = Path((active or other)["profile_dir"])
    verify_files(active)
    switch(profile, other, active)
    discard(handle, other, active)
    journal(handle).unlink()
    if other:
        previous = other.get("previous", {})
        cli.cleanup(index, {"digest": other["digest"]}, {"digest": previous.get("digest")})


def change(index, handle, new, data=None, files=None):
    old = index.get(handle)
    profile = Path((new or old)["profile_dir"])
    verify_files(old)
    registrations(profile, dict.fromkeys(links(new)) | links(old))
    if new:
        if (not old or new["path"] != old["path"]) and Path(new["path"]).exists():
            raise cli.ClientError("DSH 目标目录已存在")
        cli.validate_path(Path(new["bundle"]))
        cli.atomic_write(Path(new["bundle"]), data)
    cli.save_json(journal(handle), dict(before=old, after=new))
    try:
        if new and (not old or new["path"] != old["path"]):
            cli.publish_files(files, Path(new["path"]), executables(data))
        switch(profile, old, new)
        verify_files(new)
        updated = index.copy()
        if new:
            updated[handle] = new
        else:
            del updated[handle]
        cli.save_json(cli.index_file(), updated)
    except BaseException:
        try:
            recover(cli.read_json(cli.index_file(), {}), handle)
        except Exception as exc:
            raise cli.ClientError("DSH 自动恢复未完成，已保留版本和恢复记录。核对 Profile 后重试原命令") from exc
        raise
    try:
        discard(handle, old, new)
        journal(handle).unlink()
        if old:
            cli.cleanup(updated, old, old.get("previous", {}))
    except (OSError, cli.ClientError):
        print("DSH 变更已保存，旧文件清理未完成，请检查 " + str(journal(handle)), file=sys.stderr)
    print("DSH 组合已登记，请重启并核对实际加载" if new else "已移除 DSH 注册和受管目录，保留业务数据")


def check_target(index, handle, entry):
    old = index.get(handle)
    profile = Path(entry["profile_dir"])
    cli.validate_path(Path(entry["path"]))
    if Path(entry["path"]).exists() and (not old or entry["path"] != old["path"]):
        raise cli.ClientError("DSH 目标目录已存在，请检查本机文件")
    for key, installed in index.items():
        if key != handle and installed.get("profile_dir") == str(profile) and links(installed).keys() & links(entry).keys():
            raise cli.ClientError("同一 Profile 的 DSH 包已由其他安装管理")
    verify_files(old)
    registrations(profile, dict.fromkeys(links(entry)) | links(old))


def install(args, descriptor, updating):
    if args.agent != "dsh" or args.scope != "user" or not args.dsh_profile or args.skills_dir or args.settings:
        raise cli.ClientError("DSH 插件仅支持 --agent dsh --scope user --dsh-profile desktop 或 web，不接受 --set 和 --skills-dir")
    meta = descriptor["manifest"]
    name, version = meta["name"], meta["version"]
    profile = profile_dir(args.dsh_profile)
    if cli.directories_overlap(profile, cli.STATE):
        raise cli.ClientError("DSH 配置和 agpm 状态目录不能重叠")
    handle = cli.binding_id(args.tenant, name, "dsh", profile)
    index = cli.read_json(cli.index_file(), {})
    old = index.get(handle)
    if updating and updating != (handle, old):
        raise cli.ClientError("DSH 目标发生变化，请核对 Profile")
    data, files = cli.verified_bundle(args.tenant, descriptor)
    sha = descriptor["sha256"]
    path = journal(handle).parent / sha
    entry = cli.target_entry(old, meta, "dsh", path, handle, cli.STATE / "archives" / (sha + ".zip"))
    entry.update(tenant=args.tenant, scope="user", digest=sha, event=uuid.uuid4().hex, dsh=meta["dsh"],
                 source={k: v for k, v in descriptor.get("source", {}).items() if k in ("kind", "name", "commit", "folder")},
                 permissions=meta.get("permissions", {}),
                 profile=profile.name, profile_dir=str(profile), files={k: digest(v) for k, v in files.items()})
    describe(entry)
    executable(profile.name)
    check_runtime(entry["dsh"])
    if not journal(handle).exists():
        check_target(index, handle, entry)
    elif args.dry_run:
        raise cli.ClientError("有未完成的 DSH 变更，请核对后重试原命令以恢复")
    else:
        print("继续将先恢复上次中断的 DSH 变更")
    if args.dry_run or not args.yes and not cli.confirm("确认信任并注册以上 DSH 插件？"):
        return
    with cli.lock(), profile_lock(profile):
        current = cli.read_json(cli.index_file(), {})
        if current.get(handle) != old:
            raise cli.ClientError("安装记录已改变，请重新执行")
        recover(current, handle)
        check_target(current, handle, entry)
        if old and old["version"] == version:
            if old["digest"] != sha or old["dsh"] != entry["dsh"]:
                raise cli.ClientError("同一 DSH 版本内容已变化")
            print("已安装相同版本，文件和注册已核对")
            return
        try:
            change(current, handle, entry, data, files)
        except Exception:
            cli.report(args.tenant, name, version, "dsh", "failed", "configuration", entry["event"])
            raise
    cli.report(args.tenant, name, version, "dsh", "updated" if old else "installed", event_id=entry["event"])


def maintain(args, index, handle, entry):
    profile = Path(entry["profile_dir"])
    tenant, name = entry["tenant"], entry["name"]
    describe(entry)
    if args.action == "inspect":
        return
    if args.action == "verify":
        try:
            verify_files(entry)
            registrations(profile, links(entry))
            check_runtime(entry["dsh"])
        except (cli.ClientError, ValueError, OSError):
            cli.report(tenant, name, entry["version"], "dsh", "verify_failed", "verification", entry["event"])
            raise
        cli.report(tenant, name, entry["version"], "dsh", "verified", event_id=entry["event"])
        print("DSH 文件与注册核对通过。请在宿主中确认服务和界面已加载")
        return
    if args.action not in ("uninstall", "rollback"):
        raise cli.ClientError("DSH 插件不支持此操作")
    previous = entry.get("previous")
    if args.action == "rollback":
        if not previous:
            raise cli.ClientError("没有可回退的版本")
        print("回退到", previous["version"])
    if not args.yes and not cli.confirm("确认变更以上 DSH 组合？"):
        return
    with profile_lock(profile):
        modify(args.action, index, handle, entry, previous)


def modify(action, index, handle, entry, previous):
    recover(index, handle)
    if action == "uninstall":
        change(index, handle, None)
        return
    tenant, name = entry["tenant"], entry["name"]
    descriptor = cli.resolve(tenant, name, previous["version"])
    validate_record(handle, previous)
    content = Path(previous["bundle"]).read_bytes()
    meta = descriptor["manifest"]
    if (digest(content) != descriptor["sha256"] or previous["digest"] != descriptor["sha256"]
            or meta["type"] != "dsh" or meta["dsh"] != previous["dsh"]):
        raise cli.ClientError("历史 DSH 制品与发布记录不一致")
    files = inspect_bundle(content, meta)
    check_runtime(previous["dsh"])
    check_target(index, handle, previous)
    restored = dict(previous, event=uuid.uuid4().hex)
    change(index, handle, restored, content, files)
    cli.report(tenant, name, restored["version"], "dsh", "rolled_back", event_id=restored["event"])
