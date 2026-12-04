# type: ignore
import importlib.util
import os
from pathlib import Path

import pytest

from mixtape import _gstwheels
from tests.flaky import Timing

pytest_plugins = ["pytester"]

if _gstwheels.installed():
    # GStreamer's PyPI wheels: the venv's gst-inspect-1.0 and gst-launch-1.0 are Python scripts
    # that fail without a terminal (termios), as in a test's subprocess. Their programs, which
    # the scripts start, come first on PATH; the environment they need is this process's.
    cli = Path(importlib.util.find_spec("gstreamer_cli").origin).parent / "bin"
    os.environ["PATH"] = f"{cli}{os.pathsep}{os.environ['PATH']}"


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "covers(*sections): the example sections (name:section, as in recorder:build) whose"
        " code this test exercises; docs/ shows it under the snippet (hooks/source_lines.py)",
    )
    config.addinivalue_line(
        "markers",
        "flaky(reason): a bound this test measures with tests.flaky.timing() can break on a busy"
        " machine; when one does, the test is an xfail with its message (CONTRIBUTING.md)",
    )


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    """A test marked flaky whose timing() bound broke is an xfail, as pytest.xfail() makes one:
    `x` in the progress and XFAIL with the bound's message in the summary."""
    report = yield
    marker = item.get_closest_marker("flaky")
    if marker and report.when == "call" and report.failed and call.excinfo.errisinstance(Timing):
        first = str(call.excinfo.value).strip().splitlines()[:1]
        report.outcome = "skipped"
        report.wasxfail = f"flaky, {marker.kwargs['reason']}: {' '.join(first)}"
    return report


def pytest_terminal_summary(terminalreporter):
    """On GitHub Actions, each broken bound is a warning on the run's page too."""
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    for report in terminalreporter.stats.get("xfailed", []):
        if getattr(report, "wasxfail", "").startswith("flaky, "):
            terminalreporter.write_line(
                f"::warning title=flaky::{report.nodeid}: {report.wasxfail}"
            )


@pytest.fixture(scope="session")
def empty_config_home(tmp_path_factory):
    return tmp_path_factory.mktemp("no-user-config")


@pytest.fixture(autouse=True)
def no_config_files(monkeypatch, empty_config_home):
    """The commands of the tests read no config file, as the developer's own would change what
    they do; tests/test_config.py turns them on where it tests them."""
    monkeypatch.setenv("MIXTAPE_NO_CONFIG", "1")
    monkeypatch.delenv("MIXTAPE_CONFIG_FILE", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(empty_config_home))


@pytest.fixture
def Gst():  # noqa
    import gi

    gi.require_version("Gst", "1.0")
    from gi.repository import Gst as GstCls

    GstCls.init(None)
    return GstCls


@pytest.fixture
def pipeline(Gst):
    """Make sure test pipeline is correct and test env setup"""
    description = "videotestsrc ! queue ! fakesink"
    pipeline = Gst.parse_launch(description)
    assert isinstance(pipeline, Gst.Pipeline)
    return pipeline


@pytest.fixture
def error_pipeline(Gst):
    """Error pipeline"""
    description = "filesrc ! queue ! fakesink"
    pipeline = Gst.parse_launch(description)
    assert isinstance(pipeline, Gst.Pipeline)
    return pipeline
