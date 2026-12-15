"""Small file protocol with the optional Linux supervisor."""
import json
import os
from pathlib import Path
import tempfile


def directory():
    value = os.getenv("AGPM_UPDATE_DIR")
    return Path(value) if value else None


def status(version):
    root = directory()
    commit = os.getenv("AGPM_RUNNING_COMMIT")
    data = dict(enabled=False, version=version, commit=commit)
    if not root or not (root / "state.json").is_file():
        return data
    state = json.loads((root / "state.json").read_bytes())
    current = state["current"]
    if current["version"] != version or current["commit"] != commit:
        return data
    previous = state.get("previous")
    if previous and tuple(map(int, previous["version"].split("."))) < (0, 2, 11):
        previous = None  # Earlier releases ignore resource scopes and disabled accounts.
    return dict(data, enabled=True, busy=bool(state.get("busy")) or (root / "request.json").exists(),
                result=state.get("result"), progress=state.get("progress") if state.get("busy") else None,
                repo=state.get("repo"), latest=state.get("latest"), previous=previous,
                checked=state.get("checked"), history=state["history"], error=state.get("error"),
                available=state.get("available", False))


def identity(item):
    return f'{item["build"]}:{item["commit"]}:{item["sha256"]}'


def enqueue(state, action, target, user):
    if not state["enabled"] or state["busy"]:
        return False
    job = {"actor": user, "action": action, "target": target}
    if action == "install":
        if not state["available"] or state["error"] or target != identity(state["latest"]):
            return False
        job["release"] = state["latest"]
    elif action == "rollback":
        if not state["previous"] or target != identity(state["previous"]):
            return False
        job["release"] = state["previous"]
    elif action != "check":
        return False
    root = directory()
    with tempfile.NamedTemporaryFile(dir=root) as f:
        f.write(json.dumps(job).encode())
        f.flush()
        os.fsync(f.fileno())
        try:
            os.link(f.name, root / "request.json")
        except FileExistsError:
            return False
    return True
