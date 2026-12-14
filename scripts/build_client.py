"""Build and smoke-test one CLI on its native OS and CPU."""
import hashlib
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from agpm import __version__
from agpm.native import TARGETS, filename, read_client


def build():
    machine = platform.machine().lower()
    arch = {"aarch64": "arm64", "x86_64": "amd64"}.get(machine, machine)
    target = platform.system().lower() + "-" + arch
    if target not in TARGETS or (len(sys.argv) > 1 and sys.argv[1] != target):
        raise SystemExit(f"Unexpected build host: {target}")
    name = filename(__version__, target)
    output = ROOT / "dist/clients"
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        extra = ["--collect-submodules", "win32ctypes"] if sys.platform == "win32" else []
        subprocess.run([sys.executable, "-m", "PyInstaller", "--onefile", "--noupx", "--name", "agpm",
                        "--paths", str(ROOT), "--distpath", tmp, "--workpath", str(Path(tmp) / "work"),
                        "--specpath", tmp, *extra, str(ROOT / "scripts/standalone.py")], cwd=ROOT, check=True,
                       env=dict(os.environ, PYINSTALLER_CONFIG_DIR=tmp))
        binary = Path(tmp) / ("agpm.exe" if sys.platform == "win32" else "agpm")
        env = dict(os.environ, AGPM_STATE_DIR=str(Path(tmp) / "测试 state"), HOME=tmp, USERPROFILE=tmp)
        for key in ("AGPM_ORIGIN", "AGPM_MARKET", "AGPM_NPM_LAUNCHER", "PYTHONPATH"):
            env.pop(key, None)

        def run(*args):
            return subprocess.check_output([binary, *args], env=env, cwd=tmp, timeout=45)
        if run("--version").strip() != f"agpm {__version__}".encode():
            raise RuntimeError("Unexpected client version")
        if "市场" not in run("doctor").decode("utf-8"):
            raise RuntimeError("Client output is not UTF-8")
        run("market", "add", "test", "https://example.invalid", "--key", "01" * 32)
        if b"example.invalid" not in run("market", "list"):
            raise RuntimeError("Market registry check failed")
        run("market", "remove", "test")
        data = binary.read_bytes()
        (output / name).write_bytes(data)
        (output / name).chmod(0o755)
        (output / (name + ".sha256")).write_bytes(hashlib.sha256(data).hexdigest().encode() + b"\n")
        read_client(output, __version__, target)
        print(output / name)


if __name__ == "__main__":
    build()
