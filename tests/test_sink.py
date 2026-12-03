"""`ensure_init` loads the plugin of `mixtape[sink]`, so `mixtapesink` needs no GST_PLUGIN_PATH."""

import importlib
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

FIND = (
    "from mixtape.player import ensure_init; ensure_init(); "
    "from gi.repository import Gst; "
    "print(Gst.ElementFactory.find('mixtapesink') is not None)"
)


def test_ensure_init_finds_mixtapesink_without_gst_plugin_path(tmp_path: Path) -> None:
    """With mixtape-sink installed, `ensure_init` scans its `plugin_dir()`. Without it, a
    stand-in package with the same function points at the plugin that scripts/check built."""
    env = {k: v for k, v in os.environ.items() if k != "GST_PLUGIN_PATH"}
    if importlib.util.find_spec("mixtape_sink"):
        folder = Path(importlib.import_module("mixtape_sink").plugin_dir())
    else:
        paths = [Path(p) for p in os.environ.get("GST_PLUGIN_PATH", "").split(os.pathsep) if p]
        folder = next((p for p in paths if any(p.glob("libgstmixtape.*"))), tmp_path)
        stand_in = tmp_path / "mixtape_sink"
        stand_in.mkdir()
        (stand_in / "__init__.py").write_text(f"def plugin_dir():\n    return {str(folder)!r}\n")
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(tmp_path), env.get("PYTHONPATH")]))
    if not any(folder.glob("libgstmixtape.*")):
        pytest.skip("mixtape-sink is not installed, and no GST_PLUGIN_PATH folder has the plugin")
    done = subprocess.run(
        [sys.executable, "-c", FIND], env=env, capture_output=True, text=True, timeout=60
    )
    assert done.stdout.strip() == "True", done.stderr
