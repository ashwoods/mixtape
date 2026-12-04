"""Hatch build hook: compile the plugin with cargo and put it in the wheel.

The wheel is tagged `py3-none-<platform>`: it holds a GStreamer plugin, not a Python extension,
so it works on any Python 3 of that platform. On Linux the tag is `linux_<arch>`; CI's
`auditwheel repair` turns it into a manylinux tag.
"""

import json
import os
import platform
import subprocess
import sys
import sysconfig
from pathlib import Path
from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface

# The oldest macOS the wheel claims, and the target cargo links for. The release links GStreamer's
# PyPI wheels (macOS 10.13); Homebrew's GStreamer is newer, which the linker accepts.
MACOS_DEPLOYMENT_TARGET = "11.0"


def platform_tag() -> str:
    if sys.platform == "darwin":
        target = os.environ.get("MACOSX_DEPLOYMENT_TARGET", MACOS_DEPLOYMENT_TARGET)
        major, _, minor = target.partition(".")
        return f"macosx_{major}_{minor or 0}_{platform.machine()}"
    return sysconfig.get_platform().replace("-", "_").replace(".", "_")


class CargoBuildHook(BuildHookInterface):
    PLUGIN_NAME = "custom"

    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        if version != "standard":
            raise RuntimeError(
                "mixtape-sink builds a wheel only; an editable install has no plugin"
            )
        root = Path(self.root)
        command = ["cargo", "build", "--release", "--message-format=json-render-diagnostics"]
        if (root / "Cargo.lock").exists():
            command.append("--locked")
        env = {**os.environ}
        if sys.platform == "darwin":
            env.setdefault("MACOSX_DEPLOYMENT_TARGET", MACOS_DEPLOYMENT_TARGET)
        # cargo's messages on stdout say where the library went, whatever CARGO_TARGET_DIR is
        built = subprocess.run(
            command, cwd=root, env=env, stdout=subprocess.PIPE, text=True, check=False
        )
        if built.returncode:
            raise RuntimeError(f"{' '.join(command)} failed with exit code {built.returncode}")
        library = None
        for line in built.stdout.splitlines():
            message = json.loads(line)
            if (
                message.get("reason") == "compiler-artifact"
                and "cdylib" in message["target"]["kind"]
            ):
                # a crate that is also an rlib lists that file too
                (library,) = (
                    Path(name) for name in message["filenames"] if name.endswith((".so", ".dylib"))
                )
        if library is None:
            raise RuntimeError('cargo built no cdylib: is crate-type = ["cdylib"] set?')

        build_data["pure_python"] = False
        build_data["infer_tag"] = False
        build_data["tag"] = f"py3-none-{platform_tag()}"
        build_data["force_include"][str(library)] = f"mixtape_sink/{library.name}"
