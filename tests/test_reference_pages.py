"""The tables of the reference pages (docs/features.md, perf-output.md, pytest-plugin.md) against
the code they describe, so that a field, an option or a metric added or renamed without the page
fails here. The samples of tests/samples/ run the commands on the pages; these check the tables,
which no command prints."""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from mixtape.features import available
from mixtape.features import _option_type
from mixtape.perf import METRICS, RunStat, Stat
from mixtape.perf.aggregate import Window
from mixtape.perf.budget import STATS

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"

type Table = list[list[str]]


def tables(page: str, anchor: str) -> list[Table]:
    """The tables of the section `{ #anchor }` of a page, each as rows of cells without their
    backticks, header first."""
    text = (DOCS / page).read_text()
    start = re.search(rf"^#+ .*\{{ #{re.escape(anchor)} \}}$", text, re.M)
    assert start, f"{page} has no section #{anchor}"
    rest = text[start.end() :]
    end = re.search(r"^## ", rest, re.M)
    section = rest[: end.start()] if end else rest
    found: list[Table] = []
    current: Table | None = None
    for line in section.splitlines():
        if not line.startswith("|"):
            current = None
            continue
        cells = [c.strip().replace("`", "") for c in line.strip().strip("|").split("|")]
        if all(set(c) <= set("-: ") for c in cells):
            continue
        if current is None:
            current = []
            found.append(current)
        current.append(cells)
    return found


def first_column(table: Table) -> list[str]:
    return [row[0] for row in table[1:]]


# --- features.md ------------------------------------------------------------------------------


def test_feature_options_are_those_of_the_code() -> None:
    (table,) = tables("features.md", "options")
    documented = {(row[0], row[1]): row for row in table[1:] if not row[0].startswith("gst:")}
    found = {}
    for name in ("leaks", "perf", "tracers"):
        cls = available()[name].load()
        schema = cls._options.model_json_schema()
        for option, spec in schema["properties"].items():
            found[(name, option)] = (spec, option in schema.get("required", []))
    assert set(documented) == set(found)
    for key, (spec, required) in found.items():
        row = documented[key]
        assert row[2] == _option_type(spec), f"{key}: the type is {_option_type(spec)}"
        default = row[3]
        if default == "required":
            assert required, f"{key} is not required"
        elif default == "none":
            assert not required and spec.get("default") is None, f"{key} has a default"
        elif re.fullmatch(r"[\d.]+", default):
            assert not required and spec["default"] == float(default), f"{key}: {spec}"


# --- perf-output.md ---------------------------------------------------------------------------


def test_metrics_are_those_of_the_code() -> None:
    (table,) = tables("perf-output.md", "metrics")
    assert {row[0]: (row[1], row[4] == "yes") for row in table[1:]} == {
        name: (metric.unit, metric.compared) for name, metric in METRICS.items()
    }


def test_statistics_are_those_of_the_code() -> None:
    windows, runs = (
        tables("perf-output.md", "windows-jsonl")[1],
        tables("perf-output.md", "summary-json")[1],
    )
    assert first_column(windows) == list(Stat.model_fields)
    assert first_column(runs) == list(RunStat.model_fields)
    assert first_column(runs) == list(STATS)
    assert first_column(tables("perf-output.md", "windows-jsonl")[0]) == list(Window.model_fields)


@pytest.fixture(scope="module")
def written(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """A run of `mixtape run --feature perf,out=DIR` and a session of `pytest --mixtape-perf DIR
    --mixtape-perf-samples`: the folders they write."""
    base = tmp_path_factory.mktemp("written")
    pipeline = "audiotestsrc num-buffers=20 ! queue name=q ! fakesink"
    run = base / "run"
    subprocess.run(
        [sys.executable, "-m", "mixtape", "run", pipeline, "--feature", f"perf,out={run}"],
        check=True,
        capture_output=True,
    )
    suite = base / "suite"
    suite.mkdir()
    (suite / "test_a.py").write_text(
        "import gi\n"
        "gi.require_version('Gst', '1.0')\n"
        "from gi.repository import Gst\n"
        "def test_a():\n"
        f"    pipeline = Gst.parse_launch({pipeline!r})\n"
        "    pipeline.set_state(Gst.State.PLAYING)\n"
        "    pipeline.get_bus().timed_pop_filtered(5 * Gst.SECOND, Gst.MessageType.EOS)\n"
        "    pipeline.set_state(Gst.State.NULL)\n"
        "def test_b():\n"
        "    pass\n"
    )
    session = base / "session"
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "--mixtape-perf",
            str(session),
            "--mixtape-perf-samples",
        ],
        cwd=suite,
        check=True,
        capture_output=True,
    )
    return {"run": run, "session": session}


def test_files_are_those_the_code_writes(written: dict[str, Path]) -> None:
    page = (DOCS / "perf-output.md").read_text()
    (table,) = tables("perf-output.md", "layout")
    paths = {row[0] for row in table[1:]}
    run, session = written["run"], written["session"]
    folder = next(p for p in session.iterdir() if p.is_dir())
    for name in {p.name for p in [*run.iterdir(), *folder.iterdir()]}:
        if name.endswith(".csv"):
            assert name.removesuffix(".csv") in METRICS
            name = "<metric>.csv"
        assert f"DIR/{name}" in paths, f"{name} is not in the table of files"
    for name in {p.name for p in session.iterdir() if p.is_file()}:
        assert f"DIR/{name}" in paths, f"{name} is not in the table of files"
    assert "DIR/compare.json" in paths and "<folder>" in page


def test_fields_are_those_the_code_writes(written: dict[str, Path]) -> None:
    run, session = written["run"], written["session"]
    folder = next(p for p in session.iterdir() if p.is_dir())
    summaries = [json.loads((p / "summary.json").read_text()) for p in (run, folder)]
    (summary,) = [t for t in tables("perf-output.md", "summary-json") if t[0][0] == "Field"]
    assert set(first_column(summary)) == set().union(*summaries)
    assert {s["format_version"] for s in summaries} == {1}

    index = json.loads((session / "index.json").read_text())
    top, entry = tables("perf-output.md", "index-json")
    assert set(first_column(top)) == set(index)
    assert len(index["tests"]) == 2
    measured, idle = index["tests"]
    assert set(first_column(entry)) == set(measured) == set(idle)
    assert idle["folder"] is None
    assert {p.name for p in session.iterdir() if p.is_dir()} == {measured["folder"]}

    samples = (run / "samples.jsonl").read_text().splitlines()
    fields = first_column(tables("perf-output.md", "samples-jsonl")[0])
    assert set(json.loads(samples[0])) == set(fields)
    windows = (run / "windows.jsonl").read_text().splitlines()
    assert set(json.loads(windows[0])) == set(Window.model_fields)
    csv = (run / "process.cpu.csv").read_text().splitlines()[0]  # a core tracer's, not rs
    assert csv == "t_ns,subject,value"
    assert set(csv.split(",")) == set(fields) - {"metric"}


# --- pytest-plugin.md -------------------------------------------------------------------------


def test_plugin_options_are_those_of_the_code() -> None:
    help = subprocess.run(
        [sys.executable, "-m", "pytest", "--help"], capture_output=True, text=True, check=True
    ).stdout
    (table,) = tables("pytest-plugin.md", "options")
    documented = {row[0]: row for row in table[1:]}
    assert set(documented) == set(re.findall(r"--mixtape-[a-z-]+", help))
    assert "(default: 1.0)" in help and documented["--mixtape-perf-interval"][2] == "1.0"
    markers = subprocess.run(
        [sys.executable, "-m", "pytest", "--markers"], capture_output=True, text=True, check=True
    ).stdout
    assert "@pytest.mark.perf(metric_stat=limit, ...)" in markers


def test_marker_budgets_are_those_of_the_code() -> None:
    parts, units = tables("pytest-plugin.md", "marker")
    statistic = next(row for row in parts if row[0] == "statistic")[1]
    assert all(stat in statistic for stat in STATS)
    listed = {
        name: row[0] for row in units[1:] for name in re.findall(r"\b[a-z]+\.[a-z]+\b", row[1])
    }
    assert set(listed) | {"element.latency", "pipeline.latency"} == set(METRICS)
    for name, unit in listed.items():
        found = METRICS[name].unit
        assert found == unit or (unit == "anything else" and found not in ("ns", "%", "ratio")), (
            f"{name} is in {found}, listed under {unit}"
        )
