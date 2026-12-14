"""Run the web installer against a loopback fixture and the actual standalone build."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Thread

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from agpm import __version__, cli
from agpm.native import read_client
from agpm.package import digest

target = sys.argv[1]
payload = read_client(ROOT / "dist/clients", __version__, target)
meta = {"version": __version__, "sha256": digest(payload)}
info = {"version": __version__, "platforms": {target: {"descriptor": meta}}}


class Download(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/api/client/download/" + target:
            self.send_error(404)
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(payload)


with ThreadingHTTPServer(("127.0.0.1", 0), Download) as server, tempfile.TemporaryDirectory() as home:
    Thread(target=server.serve_forever, daemon=True).start()
    js = (ROOT / "agpm/web/market.js").read_text(encoding="utf-8")
    js = js[js.index("function nativeInstall"):js.index("function setupPrompt")]
    js += "const isTailnet = () => false, location = {origin:'http://127.0.0.1:%d'};" % server.server_port
    js += f"console.log(nativeInstall({json.dumps(info)}, '{target}').command)"
    command = subprocess.check_output(["node", "-e", js], text=True)
    env = dict(os.environ, HOME=home, USERPROFILE=home, AGPM_TEST_HOME=home,
               AGPM_STATE_DIR=str(Path(home) / "state"), NO_PROXY="127.0.0.1")
    windows = os.name == "nt"
    if windows:
        command = "$ErrorActionPreference = 'Stop'\n" + command.replace("$HOME", "$env:AGPM_TEST_HOME")
        shell = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command"]
    else:
        shell = ["/bin/sh", "-c"]

    def install(success):
        result = subprocess.run([*shell, command], cwd=home, env=env, timeout=60)
        assert (result.returncode == 0) == success

    good = payload
    payload = b"corrupt"
    install(False)
    assert not list(Path(home).rglob("agpm*"))
    payload = good
    install(True)
    payload = b"corrupt"
    install(True)
    binary, = Path(home).rglob("agpm.exe" if windows else "agpm")
    assert binary.read_bytes() == good
    binary.write_bytes(b"modified")
    install(False)
    assert binary.read_bytes() == b"modified"
    server.shutdown()

    # The Python verification routine must work with stdio pipes on all three OSes.
    config = Path(home).resolve() / "config.json"
    launcher = {"command": sys.executable, "args": ["-c", 'input();print(\'{"id":1,"result":{"protocolVersion":"1"}}\')']}
    config.write_text(json.dumps({"mcpServers": {"test": launcher}}))
    cli.verify_local("test", {"path": str(config), "agent": "custom", "key": "test", "kind": "mcp",
                              "config": launcher}, handshake=True)
