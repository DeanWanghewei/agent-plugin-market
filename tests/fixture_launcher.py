"""A real CLI subprocess with an isolated state directory and fixture keyring."""
import sys
from pathlib import Path


def launcher(state, secret=None):
    path = state.parent / "agpm"
    root = Path(__file__).resolve().parents[1]
    path.write_text(f"""#!{sys.executable}
import sys
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, {str(root)!r})
from agpm import cli
cli.STATE = Path({str(state)!r})
cli.keyring_backend = lambda: SimpleNamespace(get_password=lambda service, key: {secret!r})
sys.exit(cli.main())
""")
    path.chmod(0o700)
    return str(path)
