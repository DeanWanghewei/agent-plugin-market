"""Build a private CLI environment once per Python and dependency set."""
import fcntl
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile

if sys.version_info < (3, 11):
    raise SystemExit("请安装 Python 3.11 或更高版本")

import tomllib
try:
    import venv
except ImportError:
    raise SystemExit("请安装与当前 Python 匹配的 venv 模块")

root = Path(__file__).resolve().parents[1]
project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
requirements = project["dependencies"]
key = hashlib.sha256(repr((requirements, sys.executable, sys.version)).encode()).hexdigest()[:16]
base = Path(os.getenv("AGPM_STATE_DIR", Path.home() / ".local/state/agpm")).resolve()
try:
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    env = base / "python" / key
    python = env / "bin/python"
    ready = env / ".ready"

    with (base / ".bootstrap.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        healthy = False
        if ready.is_file() and os.access(python, os.X_OK):
            try:
                healthy = subprocess.run([python, "-I", "-c", "import cryptography, keyring, tomlkit"],
                                         stderr=subprocess.DEVNULL).returncode == 0
            except OSError:
                pass
        if not healthy:
            print("agpm 正在初始化客户端依赖…", file=sys.stderr)
            try:
                venv.EnvBuilder(with_pip=True, clear=True).create(env)
            except subprocess.CalledProcessError:
                raise SystemExit("创建虚拟环境失败，请检查 venv 和 ensurepip（Ubuntu 可安装 python3-venv）")
            try:
                subprocess.run(
                    [python, "-I", "-m", "pip", "install", "--disable-pip-version-check",
                     "--no-input", "--progress-bar", "off", *requirements],
                    check=True, stdout=sys.stderr, cwd=env,
                )
            except subprocess.CalledProcessError:
                raise SystemExit("依赖安装失败，请检查网络、PIP_INDEX_URL 或离线 PIP_FIND_LINKS")
            ready.touch()
        current = env.parent / "current"
        if not current.is_symlink() or current.readlink() != Path(key):
            with tempfile.TemporaryDirectory(dir=env.parent) as tmp:
                link = Path(tmp) / "current"
                link.symlink_to(key, target_is_directory=True)
                link.replace(current)
except PermissionError as exc:
    raise SystemExit(f"没有写入权限，请检查沙箱授权和 AGPM_STATE_DIR · {exc.filename or base}")
print(python)
