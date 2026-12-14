"""Include the matching CLI in server wheels without requiring Node at build time."""
from hashlib import sha256
import os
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
        # setuptools reuses build/lib between full and lightweight wheel builds.
        for previous in target.parent.glob("agent-plugin-market-*.tgz"):
            previous.unlink()
        target.write_bytes(build_client(Path.cwd(), version))
        output = target.parent / "clients"
        for previous in output.glob("agpm-*"):
            previous.unlink()
        source = os.getenv("AGPM_BUNDLE_CLIENTS")
        if source:
            native = run_path("agpm/native.py")
            output.mkdir(exist_ok=True)
            for platform in native["TARGETS"]:
                name = native["filename"](version, platform)
                data = native["read_client"](Path(source), version, platform)
                (output / name).write_bytes(data)
                (output / (name + ".sha256")).write_bytes(sha256(data).hexdigest().encode())


setup(cmdclass={"build_py": BuildWithClient})
