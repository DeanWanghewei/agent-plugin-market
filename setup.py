"""Include the matching CLI in server wheels without requiring Node at build time."""
from pathlib import Path
from runpy import run_path

from setuptools import setup
from setuptools.command.build_py import build_py


class BuildWithClient(build_py):
    def run(self):
        super().run()
        if self.editable_mode:
            return
        version = self.distribution.get_version()
        build_client = run_path("agpm/client_package.py")["build_client"]
        target = Path(self.build_lib) / "agpm" / f"agent-plugin-market-{version}.tgz"
        target.write_bytes(build_client(Path.cwd(), version))


setup(cmdclass={"build_py": BuildWithClient})
