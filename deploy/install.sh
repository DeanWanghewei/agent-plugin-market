#!/bin/sh
# Run as root from a trusted checkout. Does not change a running service.
set -eu
cd "$(dirname "$0")"
test "$(id -u)" = 0
python=${PYTHON:-python3}
"$python" -c 'import sys; assert sys.version_info >= (3,11)'
if ! id agenthub >/dev/null 2>&1; then
  useradd --system --home-dir /var/lib/agent-hub --shell /usr/sbin/nologin agenthub
fi
install -d -m 0755 /opt/agent-hub /etc/agent-hub
install -d -o agenthub -g agenthub -m 0700 /var/lib/agent-hub /var/lib/agent-hub/data
"$python" -m venv /opt/agent-hub/runner
/opt/agent-hub/runner/bin/python -I -m pip install --only-binary=:all: 'cryptography>=44' 'httpx>=0.28'
install -m 0644 supervisor.py /opt/agent-hub/
install -m 0644 agent-hub.service /etc/systemd/system/
if ! test -e /etc/agent-hub/server.env; then
  install -m 0600 server.env.example /etc/agent-hub/server.env
fi
systemctl daemon-reload
echo '配置 /etc/agent-hub/server.env 后执行 systemctl enable --now agent-hub'
