#!/bin/sh
# Run as root from a trusted checkout. Does not change a running service.
set -eu
umask 022
cd "$(dirname "$0")"
test "$(id -u)" = 0
python=${PYTHON:-python3}
"$python" -c 'import sys; assert sys.version_info >= (3,11)'
if ! id agenthub >/dev/null 2>&1; then
  useradd --system --home-dir /var/lib/agent-hub --shell /usr/sbin/nologin agenthub
fi
install -d -m 0755 /opt/agent-hub /etc/agent-hub
install -d -o agenthub -g agenthub -m 0700 /var/lib/agent-hub /var/lib/agent-hub/data
# Alternate between two dedicated slots. A failed pip run leaves the active
# interpreter (including a legacy runner directory) untouched.
(
cd /opt/agent-hub
exec 9>.install.lock
"$python" -c 'import fcntl; fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)'
for link in runner-current runner-next; do
  if [ -L "$link" ]; then
    case "$(readlink "$link")" in runner-a|runner-b) ;; *) exit 1 ;; esac
  elif [ -e "$link" ]; then
    echo "Refusing to replace unmanaged $link" >&2
    exit 1
  fi
done
slot=runner-a
if [ "$(readlink runner-current || true)" = runner-a ]; then slot=runner-b; fi
if [ -L "$slot" ] || { [ -e "$slot" ] && [ ! -f ".$slot.managed" ]; }; then
  echo "Refusing to replace unmanaged $slot" >&2
  exit 1
fi
touch ".$slot.managed"
"$python" -m venv --clear "$slot"
"$slot/bin/python" -I -m pip install --only-binary=:all: 'cryptography>=44' 'httpx>=0.28'
"$slot/bin/python" -I -c 'import cryptography, httpx'
ln -sfn "$slot" runner-next
"$python" -c 'import os; os.replace("runner-next", "runner-current")'
)
install -m 0644 supervisor.py /opt/agent-hub/
install -m 0644 agent-hub.service /etc/systemd/system/
if ! test -e /etc/agent-hub/server.env; then
  install -m 0600 server.env.example /etc/agent-hub/server.env
fi
systemctl daemon-reload
echo '配置 /etc/agent-hub/server.env 后执行 systemctl enable --now agent-hub'
