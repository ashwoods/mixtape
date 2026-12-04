"""GStreamer's PyPI wheels (`mixtape[gst]`): mixtape repairs what their `.pth` does to a Python
started from another one."""

import os
import subprocess
import sys
import types

import pytest

from mixtape import _gstwheels

WHEELS = pytest.mark.skipif(not _gstwheels.installed(), reason="needs GStreamer's PyPI wheels")


@pytest.fixture
def wheels(monkeypatch: pytest.MonkeyPatch) -> None:
    """A Python whose `.pth` of the wheels ran, as far as `repair()` sees."""
    monkeypatch.setitem(sys.modules, "gstreamer_libs", types.ModuleType("gstreamer_libs"))
    monkeypatch.setattr(sys, "path", list(sys.path))
    for key in (
        *_gstwheels.SINGLE_PATHS,
        "GST_REGISTRY",
        "GST_PLUGIN_SCANNER",
        "GST_PLUGIN_PATH",
        "GST_PLUGIN_PATH_1_0",
    ):
        monkeypatch.delenv(key, raising=False)


@pytest.mark.usefixtures("wheels")
def test_repair_keeps_the_first_of_a_doubled_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GST_REGISTRY_1_0", "/v/registry.bin:/v/registry.bin")
    monkeypatch.setenv("GST_PLUGIN_SCANNER_1_0", "/v/scanner:/v/scanner")
    monkeypatch.setenv("GST_PYTHONPATH_1_0", "/v/py:/v/py")
    sys.path.append("/v/py:/v/py")

    _gstwheels.repair()

    assert os.environ["GST_REGISTRY"] == "/v/registry.bin"
    assert os.environ["GST_PLUGIN_SCANNER"] == "/v/scanner"
    assert not set(_gstwheels.SINGLE_PATHS) & set(os.environ)  # a child's .pth sets them anew
    assert "/v/py:/v/py" not in sys.path
    assert sys.path[-1] == "/v/py"


@pytest.mark.usefixtures("wheels")
def test_repair_puts_gst_plugin_path_first(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GST_PLUGIN_PATH", "/mine:/v/plugins")
    monkeypatch.setenv("GST_PLUGIN_PATH_1_0", "/v/plugins:/v/more")

    _gstwheels.repair()

    assert os.environ["GST_PLUGIN_PATH_1_0"] == "/mine:/v/plugins:/v/more"


def test_repair_changes_nothing_without_the_wheels(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(sys.modules, "gstreamer_libs", raising=False)
    monkeypatch.setenv("GST_REGISTRY_1_0", "/a:/b")
    monkeypatch.setenv("GST_PLUGIN_PATH", "/mine")
    monkeypatch.delenv("GST_PLUGIN_PATH_1_0", raising=False)

    _gstwheels.repair()

    assert os.environ["GST_REGISTRY_1_0"] == "/a:/b"
    assert "GST_PLUGIN_PATH_1_0" not in os.environ


@WHEELS
def test_a_python_started_from_one_with_the_wheels_has_gstreamer() -> None:
    """The bug that happened: this process, a Python with the wheels that imported mixtape,
    starts one that initialises GStreamer before it imports mixtape (examples/perf_late.py).
    Without the repair the child's `.pth` doubles every single path: its plugin scanner fails,
    GStreamer loads every plugin into the process with CRITICAL warnings, and the registry goes
    to a file named after both paths."""
    code = (
        "import os, gi\n"
        "gi.require_version('Gst', '1.0')\n"
        "from gi.repository import Gst\n"
        "Gst.init(None)\n"
        "assert Gst.ElementFactory.make('x264enc') is not None\n"
        "print(os.environ['GST_REGISTRY_1_0'])\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=300, check=False
    )
    assert done.returncode == 0, done.stderr
    assert ":" not in done.stdout.strip()
    assert "CRITICAL" not in done.stderr
