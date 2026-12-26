"""Build an AI Workflow DSH release without importing or executing its code."""
import argparse
import io
import json
from pathlib import Path
import re
import stat
import sys
import zipfile

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from agpm.package import inspect_bundle


# The workspace layout matters. Both DSH plugins read files two levels up.
SHARED = """
    board.py execution.py session_deliverables.py session_replay.py stage_inputs.py
    request_metrics.py run_storage.py delivery_storage.py checkout_storage.py work_environment.py
    workflow_browser.py workflow_checks.py merge_verification.py local_merge.py providers.py simulated.py
    index.html step-catalog.js steps.js markdown.js traces.js workflow-checks.js task-files.js
    workspace.js step-panel.js questions.js task-view.js project-tree.js project-tree.css
    local-merge.js local-merge.css template-view.js assignment-view.js workspace.css task-view.css
    template-view.css assignment-view.css
""".split()
PLUGINS = {
    "dsh-workflow-project": """
        agent.js native-cli.js sessions.js group-chat.js runner.py task_chat.py
        session_workflow.py session_scope.py session_recovery.py
    """.split(),
    "dsh-code-viewer": ["syntax.js", "viewer.js", "viewer.css"],
    "dsh-workflow-board": """
        client.js panel.css dashboard.js workspaces.js environment.js replay.js
        dock.js dock.css picker.js picker.css sidebar.js sidebar.css session-groups.js session-groups.css
    """.split(),
}
RUNTIME = SHARED + [
    f"plugins/{folder}/{filename}" for folder, entries in PLUGINS.items()
    for filename in ["package.json", "cordis.patch.yml", "index.js", *entries]
]


def pack(source, output, version=None):
    root = source.resolve(strict=True)
    files = {}
    remaining = 64 * 1024 * 1024
    runtime = list(RUNTIME)
    # Older releases do not use the assessment panel.
    if (root / "assessment.js").exists():
        runtime.append("assessment.js")
    for name in runtime:
        path = root / name
        info = path.lstat()
        if path.resolve() != path or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError(f"只允许源码树内的普通文件，拒绝链接或特殊文件 {name}")
        with path.open("rb") as stream:
            files[name] = stream.read(remaining + 1)
        remaining -= len(files[name])
        if remaining < 0:
            raise ValueError("运行文件超过 64 MiB")

    board = files["plugins/dsh-workflow-board/index.js"].decode("utf-8")
    shared = re.findall(r"""['"`]\.\./\.\./([\w./-]+\.(?:js|css|html))['"`]""", board)
    missing = sorted(set(shared) - files.keys())
    if missing:
        raise ValueError("看板引用了未打包的共享资源，请核对运行文件清单 " + ", ".join(missing))

    plugins = []
    for folder in PLUGINS:
        path = f"plugins/{folder}"
        pkg = json.loads(files[f"{path}/package.json"])
        if pkg["name"] != f"@local/{folder}":
            raise ValueError(f"插件名称与目录不匹配 {path}")
        item = dict(path=path, name=pkg["name"], version=pkg["version"])
        if folder == "dsh-code-viewer":
            item["embedded"] = True
        if folder == "dsh-workflow-board":
            item["requires"] = ["@local/dsh-workflow-project", "@local/dsh-code-viewer"]
        plugins.append(item)
    if version is None:
        versions = {p["version"] for p in plugins if not p.get("embedded")}
        if len(versions) != 1:
            raise ValueError("项目服务和看板版本不同，请用 --version 指定整包版本")
        version = versions.pop()
    manifest = dict(schemaVersion=1, type="dsh", name="ai-workflow", version=version,
                    title="AI Workflow", description="在 DSH 中管理项目、任务和研发流程，查看代码与变更。",
                    dsh=dict(plugins=plugins, node=22, python="3.10",
                             services=["webServer", "connection"], files=runtime))
    files["plugin.json"] = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode()
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as bundle:
        for name, content in files.items():
            bundle.writestr(zipfile.ZipInfo(name), content, compress_type=zipfile.ZIP_DEFLATED)
    inspect_bundle(data.getvalue(), manifest)
    output.mkdir(mode=0o700, parents=True)
    (output / "plugin.json").write_bytes(files["plugin.json"])
    (output / f"ai-workflow-{version}.zip").write_bytes(data.getvalue())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="从 AI Workflow 源码生成 Agent Hub 组合包")
    parser.add_argument("source", type=Path, help="AI Workflow 源码目录")
    parser.add_argument("output", type=Path, help="新的输出目录")
    parser.add_argument("--version", help="整包版本，默认采用两个注册插件的共同版本")
    args = parser.parse_args()
    try:
        pack(args.source, args.output, args.version)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        parser.error(f"打包失败，请核对源码和输出目录。{exc}")
    print(f"已生成清单和 ZIP，发布前请检查 {args.output}")
