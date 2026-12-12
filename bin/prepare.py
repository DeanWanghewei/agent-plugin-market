"""Build a private CLI environment once per Python and dependency set."""
import fcntl
import hashlib
import os
from pathlib import Path
import subprocess
import sys

if sys.version_info < (3, 11):
    raise SystemExit("请安装 Python 3.11 或更高版本")

import tomllib
import venv

root = Path(__file__).resolve().parents[1]
project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
requirements = project["dependencies"]
key = hashlib.sha256(repr((requirements, sys.executable, sys.version)).encode()).hexdigest()[:16]
base = Path(os.getenv("AGPM_STATE_DIR", Path.home() / ".local/state/agpm")).resolve()
base.mkdir(mode=0o700, parents=True, exist_ok=True)
env = base / "python" / key
python = env / "bin/python"
ready = env / ".ready"

with (base / ".bootstrap.lock").open("a") as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    if not ready.exists() or not python.exists():
        print("agpm 正在初始化客户端依赖…", file=sys.stderr)
        venv.EnvBuilder(with_pip=True, clear=True).create(env)
        subprocess.run(
            [python, "-I", "-m", "pip", "install", "--disable-pip-version-check", "--no-input",
             "--quiet", *requirements],
            check=True, stdout=sys.stderr, cwd=env,
        )
        ready.touch()
print(python)
