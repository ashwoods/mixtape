"""GStreamer's PyPI wheels (`mixtape[gst]`): mixtape repairs what their `.pth` does to a Python
started from another one."""

import os
import subprocess
import sys
import types
from collections.abc import Iterator
from pathlib import Path

import pytest

from mixtape import _gstwheels

WHEELS = pytest.mark.skipif(not _gstwheels.installed(), reason="needs GStreamer's PyPI wheels")


@pytest.fixture(scope="module", autouse=True)
def unchanged_environment() -> Iterator[None]:
    """The bug that happened: a test left what `repair()` set, `GST_PLUGIN_SCANNER=/v/scanner`,
    in the environment of its pytest worker, and every GStreamer the worker started after it
    warned that its plugin scanner failed. Checked once the tests' monkeypatches are undone."""
    before = {k: v for k, v in os.environ.items() if k.startswith("GST_")}
    yield
    assert {k: v for k, v in os.environ.items() if k.startswith("GST_")} == before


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
        # delenv records nothing for a variable that is not set: its teardown would then keep
        # what repair() sets
        monkeypatch.setenv(key, "")
        monkeypatch.delenv(key)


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


@pytest.mark.usefixtures("wheels")
def test_a_nested_start_keeps_gst_plugin_path_first(monkeypatch: pytest.MonkeyPatch) -> None:
    """The child inherits the parent's repaired list, and its `.pth` prepends the wheels' folder
    to it again."""
    monkeypatch.setenv("GST_PLUGIN_PATH", "/mine")
    monkeypatch.setenv("GST_PLUGIN_PATH_1_0", "/v/plugins:/mine:/v/plugins")

    _gstwheels.repair()

    assert os.environ["GST_PLUGIN_PATH_1_0"] == "/mine:/v/plugins"


@pytest.mark.usefixtures("wheels")
def test_the_first_start_is_announced(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """GStreamer builds the wheels' registry silently, for up to a few minutes."""
    registry = tmp_path / "registry.bin"
    monkeypatch.setenv("GST_REGISTRY", str(registry))  # where repair() hands it on

    _gstwheels.announce_first_start()
    registry.touch()
    _gstwheels.announce_first_start()

    assert caplog.messages == [
        "GStreamer is building its plugin registry: the first start takes up to a few minutes"
    ]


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
