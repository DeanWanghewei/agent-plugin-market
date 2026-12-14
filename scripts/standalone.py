"""PyInstaller entry point. Include CA roots even without a system Python."""
import os
import ssl
import sys

import certifi

from agpm.cli import main

# Preserve the OS and administrator's CA settings, adding public roots when absent.
if not ssl.create_default_context().get_ca_certs():
    os.environ.setdefault("SSL_CERT_FILE", certifi.where())

if sys.platform == "win32":
    # Windows pipes otherwise inherit the local ANSI code page.
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")

sys.exit(main())
