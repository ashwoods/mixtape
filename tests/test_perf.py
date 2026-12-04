import io
import json
import os
import re
import subprocess
import sys
import textwrap
import time
from pathlib import Path
from typing import Any

import pytest

from mixtape import Player
from mixtape.exceptions import FeatureError
from mixtape.perf import RUST, Artifacts, Sample, Totals, TracerLog, percentile, rates, window
from mixtape.features.perf.reader import RingTail

FIXTURES = Path(__file__).parent / "fixtures" / "perf"
"""Recorded from `videotestsrc num-buffers=3 ! video/x-raw,width=64,height=48 ! queue name=q
! queue name=u max-size-buffers=0 max-size-bytes=0 max-size-time=0 ! fakesink sync=true`
with `latency(flags=element+pipeline);stats;queue-levels;buffer-lateness;pad-push-timings`;
the debug log (`gst-debug.txt`, as `*.log` is ignored) keeps two records of each kind it ignores"""
PADS = ("videotestsrc0:src", "capsfilter0:src", "q:src", "u:src")
FRAME = 64 * 48 * 8  # the first format videotestsrc offers, 16 bits a channel


def rust_tracers(Gst: Any) -> bool:
    return isinstance(Gst.Registry.get().lookup_feature("queue-levels"), Gst.TracerFactory)


# -- parsers -- #


def test_the_tracer_log_gives_latencies_and_buffers_per_pad() -> None:
    parser = TracerLog()
    with open(FIXTURES / "gst-debug.txt") as log:
        assert all(map(parser.line, log))  # every line is the tracers' own
    assert not parser.line("0:00:00.1 1 0x1 WARN videotestsrc gstvideotestsrc.c:1:f: hello")
    assert parser.elements == {
        0: "videotestsrc0",
        1: "q",
        2: "u",
        3: "fakesink0",
        4: "pipeline0",
        5: "capsfilter0",
    }
    samples, counts = parser.take()
    by: dict[str, dict[str, list[float]]] = {}
    for sample in samples:
        by.setdefault(sample.metric, {}).setdefault(sample.subject, []).append(sample.value)
    assert {metric: set(subjects) for metric, subjects in by.items()} == {
        "element.latency": {"capsfilter0", "q", "u"},
        "pipeline.latency": {"videotestsrc0→fakesink0"},
        "pad.interval": set(PADS),
    }
    assert by["element.latency"]["q"] == [77083, 121208, 178292]
    assert by["pipeline.latency"]["videotestsrc0→fakesink0"] == [1091959, 1211084, 104217084]
    assert all(len(values) == 2 for values in by["pad.interval"].values())
    assert counts == dict.fromkeys(PADS, (3, 3 * FRAME))
    assert parser.take() == ([], dict.fromkeys(PADS, (0, 0)))  # the pads stay, the counts not


def test_the_tracer_log_keeps_the_names_but_not_the_samples_when_not_collecting() -> None:
    parser = TracerLog()
    parser.collecting = False
    with open(FIXTURES / "gst-debug.txt") as log:
        for line in log:
            parser.line(line)
    assert parser.take() == ([], {}) and len(parser.pads) == 8


def test_the_rust_csvs_give_queue_levels_lateness_and_push_times() -> None:
    def parse(name: str) -> list[Sample]:
        return RUST[name]((FIXTURES / f"{name}.csv").read_text().splitlines())

    levels = parse("queue-levels")
    assert {s.metric for s in levels} == {
        "queue.bytes",
        "queue.buffers",
        "queue.time",
        "queue.fill",
    }
    fill = [s for s in levels if s.metric == "queue.fill"]
    assert {s.subject for s in fill} == {"q"}  # `u` has no limits
    assert [s.value for s in fill][:2] == [33333333 / 1e9, 0]  # time is the fullest limit
    u = [s.value for s in levels if s.metric == "queue.buffers" and s.subject == "u"]
    assert u == [1, 0, 1, 2, 1, 0]
    assert parse("buffer-lateness") == [
        Sample(102592917, "pad.lateness", "u:src", -32637624),
        Sample(205883292, "pad.lateness", "u:src", 37125543),
    ]
    push = parse("pad-push-timings")
    assert len(push) == 12 and {s.subject for s in push} == set(PADS)
    assert max(push, key=lambda s: s.value) == Sample(102592917, "pad.push", "u:src", 103163458)


def test_queue_fill_stops_at_full_when_the_last_buffer_passes_a_limit() -> None:
    # measured on 1280x720 frames of 5529600 bytes: the queue under its 10485760-byte
    # default takes a second frame and holds 11059200 bytes
    lines = ["1,q,0x1,11059200,66666667,2,10485760,1000000000,200"]
    samples = RUST["queue-levels"](lines)
    assert Sample(1, "queue.bytes", "q", 11059200) in samples
    assert Sample(1, "queue.fill", "q", 1.0) in samples


def test_the_rust_csvs_keep_commas_in_names_and_skip_what_is_not_a_row() -> None:
    lines = ["1,a,b:src,0x1,5", "", "garbage", "2,c:src,0x2,x"]
    assert RUST["pad-push-timings"](lines) == [Sample(1, "pad.push", "a,b:src", 5)]


def test_the_tracer_log_keeps_commas_and_quotes_in_names() -> None:
    # as GStreamer 1.28 prints them for `queue name="a,b"`: with `%s`, not quoted
    parser = TracerLog()
    parser.record(
        "new-element, thread-id=(guint64)1, ts=(guint64)5, ix=(uint)1, "
        "parent-ix=(uint)4294967295, name=(string)a,b, type=(string)GstQueue, is-bin=(boolean)0;"
    )
    parser.record(
        'new-pad, thread-id=(guint64)1, ix=(uint)2, parent-ix=(uint)1, name=(string)"s, '
        "type=(string)GstPad, is-ghostpad=(boolean)0, pad-direction=(GstPadDirection)1;"
    )
    parser.record(
        "element-latency, element-id=(string)0x1, element=(string)a,b, src=(string)src, "
        "time=(guint64)7, ts=(guint64)9;"
    )
    parser.record(
        'latency, src-element-id=(string)0x2, src-element=(string)"x, src=(string)src, '
        "sink-element-id=(string)0x3, sink-element=(string)y,z, sink=(string)sink, "
        "time=(guint64)8, ts=(guint64)10;"
    )
    assert parser.elements == {1: "a,b"} and parser.created == {"a,b": 5}
    assert parser.pads == {2: '"s'}
    assert parser.take()[0] == [
        Sample(9, "element.latency", "a,b", 7),
        Sample(10, "pipeline.latency", '"x→y,z', 8),
    ]


def test_the_tracer_log_finds_a_renamed_element_by_its_type_and_relabels_it() -> None:
    def new(ix: int, name: str, kind: str) -> None:
        parser.record(
            f"new-element, thread-id=(guint64)1, ts=(guint64){ix * 10}, ix=(uint){ix}, "
            f"parent-ix=(uint)4294967295, name=(string){name}, type=(string){kind}, "
            "is-bin=(boolean)0;"
        )

    def buffer(ix: int) -> None:
        parser.record(
            f"buffer, thread-id=(guint64)1, ts=(guint64)50, pad-ix=(uint)9, element-ix=(uint){ix}, "
            "buffer-size=(uint)4, buffer-ts=(guint64)0, buffer-duration=(guint64)0, "
            "buffer-flags=(GstBufferFlags)0, buffer-refcount=(uint)1;"
        )

    parser = TracerLog()
    new(1, "src", "GstFakeSrc")
    new(2, "gone", "GstIdentity")  # an element of an earlier pipeline
    new(3, "identity0", "GstIdentity")  # created as, renamed to `renamed` since
    assert parser.types == {1: "GstFakeSrc", 2: "GstIdentity", 3: "GstIdentity"}
    live = {"src": "GstFakeSrc", "renamed": "GstIdentity", "x": "GstQueue"}
    # `x` has no record of its type; `renamed` is the newest of its own that nothing has
    # the name of now, not `gone`
    assert parser.unknown(live, ["src", "renamed", "x"]) == ["x"]
    assert parser.elements == {1: "src", 2: "gone", 3: "renamed"}
    assert parser.created == {"src": 10, "gone": 20, "renamed": 30}
    buffer(3)
    assert next(iter(parser.take()[1])).startswith("renamed:")
    assert parser.unknown(live, ["renamed"]) == []  # known now: a second call changes nothing
    assert parser.elements[3] == "renamed"
    # the bin makes it again on the next play, as identity1, and renames it: the newer wins
    new(4, "identity1", "GstIdentity")
    assert parser.unknown(live, ["renamed"]) == []
    assert parser.elements[4] == "renamed" and parser.created["renamed"] == 40
    assert "identity1" not in parser.created


# -- aggregation -- #


def test_percentiles_interpolate_between_ranks() -> None:
    assert percentile([1, 2, 3, 4], 0.5) == 2.5
    assert percentile([5], 0.95) == 5
    assert percentile([0, 10], 0.95) == pytest.approx(9.5)


def test_a_window_has_the_statistics_of_each_metric_and_subject() -> None:
    samples = [
        Sample(3, "element.latency", "q", 30),
        Sample(1, "element.latency", "q", 10),
        Sample(2, "element.latency", "q", 20),
        Sample(2, "element.latency", "x", 7),
    ]
    result = window(samples, 0, 10)
    q = result.metrics["element.latency"]["q"]
    assert (q.n, q.mean, q.p50, q.max, q.last) == (3, 20, 20, 30, 30)  # last by time
    assert q.p95 == pytest.approx(29)
    assert set(result.metrics["element.latency"]) == {"q", "x"}


def test_rates_are_per_second_over_the_window() -> None:
    samples = rates({"q:src": (15, 1000)}, 0, 500_000_000)
    assert samples == [
        Sample(500_000_000, "pad.buffers", "q:src", 30),
        Sample(500_000_000, "pad.bitrate", "q:src", 16000),
    ]
    assert rates({"q:src": (1, 1)}, 5, 5) == []


def test_totals_have_the_statistics_of_the_whole_run() -> None:
    totals = Totals()
    totals.add(Sample(i, "pad.push", "q:src", i) for i in range(1, 101))
    stat = totals.stats()["pad.push"]["q:src"]
    assert (stat.n, stat.mean, stat.p50, stat.max) == (100, 50.5, 50.5, 100)
    assert stat.p99 == pytest.approx(99.01)


def test_the_artifacts_have_every_sample_window_and_the_run(tmp_path: Path) -> None:
    (tmp_path / "pad.push.csv").write_text("stale")
    (tmp_path / "notes.csv").write_text("kept")
    (tmp_path / "summary.json").write_text("{}")  # of a run that crashed after it
    (tmp_path / "report.html").write_text("stale")
    artifacts = Artifacts(tmp_path)
    assert not (tmp_path / "summary.json").exists() and not (tmp_path / "report.html").exists()
    first = [Sample(1, "element.latency", "q", 10), Sample(2, "queue.fill", "q", 0.5)]
    artifacts.add(first, window(first, 0, 5))
    second = [Sample(6, "element.latency", "q", 30)]
    artifacts.add(second, window(second, 5, 10))
    artifacts.finish({"pipeline": "p"})
    assert not (tmp_path / "pad.push.csv").exists() and (tmp_path / "notes.csv").exists()
    lines = (tmp_path / "samples.jsonl").read_text().splitlines()
    assert json.loads(lines[0]) == {
        "t_ns": 1,
        "metric": "element.latency",
        "subject": "q",
        "value": 10,
    }
    assert len(lines) == 3
    assert (tmp_path / "element.latency.csv").read_text().splitlines() == [
        "t_ns,subject,value",
        "1,q,10",
        "6,q,30",
    ]
    windows = [json.loads(w) for w in (tmp_path / "windows.jsonl").read_text().splitlines()]
    assert [(w["start"], w["end"]) for w in windows] == [(0, 5), (5, 10)]
    summary = json.loads((tmp_path / "summary.json").read_text())
    assert summary["pipeline"] == "p" and summary["windows"] == 2
    assert summary["format_version"] == 1
    latency = summary["metrics"]["element.latency"]
    assert latency["unit"] == "ns" and latency["subjects"]["q"]["mean"] == 20


# -- the log reader -- #


class Rings:
    """The rings of the ring buffer logger, as `get_logs` gives them: a string for each thread
    of at most `size` bytes, from whose start whole lines are dropped as it fills."""

    def __init__(self, size: int = 1 << 20) -> None:
        self.size = size
        self.threads: dict[str, str] = {}

    def log(self, thread: str, line: str) -> None:
        text = self.threads.get(thread, "") + line + "\n"
        while len(text) > self.size:
            text = text[text.index("\n") + 1 :]
        self.threads[thread] = text

    def __call__(self) -> list[str]:
        return list(self.threads.values())


def other(ts: int, thread: str, text: str) -> str:
    """A line of a category that is not the tracers'."""
    return f"0:00:00.{ts:09d} 1 {thread} WARN cat file.c:1:func:<obj> {text}"


def ring_tail(rings: Rings, echo: io.StringIO | None) -> RingTail:
    return RingTail(echo, rings, size=rings.size, poll=3600)  # reads when asked


def test_the_reader_parses_the_tracer_lines_and_echoes_the_others() -> None:
    lines = (FIXTURES / "gst-debug.txt").read_text().splitlines()
    rings, echo = Rings(), io.StringIO()
    stray = other(1, "0x1", "hello")
    for line in lines[:40]:
        rings.log(line.split()[2], line)
    rings.log("0x1", stray)
    tail = ring_tail(rings, echo)
    try:
        tail.collect(True)
        for line in lines[40:]:
            rings.log(line.split()[2], line)
        samples, counts = tail.take()
    finally:
        tail.close()
    assert echo.getvalue() == stray + "\n"
    assert counts == dict.fromkeys(PADS, (3, 3 * FRAME))
    assert len([s for s in samples if s.metric == "element.latency"]) == 9
    assert tail.lost == 0


def test_the_reader_takes_only_the_new_lines_in_time_order() -> None:
    rings, echo = Rings(), io.StringIO()
    tail = ring_tail(rings, echo)
    try:
        rings.log("0xa", other(3, "0xa", "a3"))
        rings.log("0xb", other(2, "0xb", "b2"))
        rings.log("0xa", other(5, "0xa", "a5"))
        rings.log("0xb", other(4, "0xb", "b4"))
        tail.catch_up()
        tail.catch_up()  # the rings are as they were
        assert [line.split()[-1] for line in echo.getvalue().splitlines()] == [
            "b2",
            "a3",
            "b4",
            "a5",
        ]
        rings.log("0xb", other(6, "0xb", "b6"))
        rings.log("0xb", other(7, "0xb", "b7"))
        echo.seek(0)
        echo.truncate()
        tail.catch_up()
    finally:
        tail.close()
    assert [line.split()[-1] for line in echo.getvalue().splitlines()] == ["b6", "b7"]
    assert tail.lost == 0


def test_the_reader_anchors_on_a_message_that_ends_in_a_newline() -> None:
    """The ring keeps the newlines of a message: `multi\nline\n` is stored with one more."""
    rings, echo = Rings(), io.StringIO()
    tail = ring_tail(rings, echo)
    try:
        rings.log("0xa", other(1, "0xa", "multi\nline\n"))
        tail.catch_up()
        assert echo.getvalue() == other(1, "0xa", "multi\nline\n") + "\n"
        rings.log("0xa", other(2, "0xa", "next"))
        rings.log("0xa", other(3, "0xa", "line\n"))  # ends as the first did, and as it continues
        tail.catch_up()
    finally:
        tail.close()
    assert echo.getvalue().count("next") == 1 and echo.getvalue().count("multi") == 1
    assert echo.getvalue().endswith(other(3, "0xa", "line\n") + "\n")
    assert tail.lost == 0


def test_the_reader_finds_the_thread_of_a_ring_that_starts_inside_a_message() -> None:
    rings, echo = Rings(size=500), io.StringIO()
    tail = ring_tail(rings, echo)
    try:
        for i in range(30):  # the ring drops the first lines of the oldest message as it fills
            rings.log("0xa", other(i, "0xa", f"message {i:<20}\nand its second line\n"))
            tail.catch_up()
    finally:
        tail.close()
    assert not rings.threads["0xa"].startswith("0:00")  # the ring does start inside one
    assert [echo.getvalue().count(f"message {i} ") for i in range(30)] == [1] * 30
    assert tail.lost == 0


def test_the_poll_thread_survives_a_ring_it_cannot_read(caplog: pytest.LogCaptureFixture) -> None:
    rings, echo = Rings(), io.StringIO()
    calls = 0

    def get_logs() -> list[str]:
        nonlocal calls
        calls += 1
        if calls <= 3:
            raise ValueError("invalid utf-8")
        return rings()

    tail = RingTail(echo, get_logs, size=rings.size, poll=0.01)
    try:
        rings.log("0xa", other(1, "0xa", "later"))
        deadline = time.monotonic() + 5
        while "later" not in echo.getvalue() and time.monotonic() < deadline:
            time.sleep(0.01)
    finally:
        tail.close()
    assert "later" in echo.getvalue()  # read by the thread, after its failures
    assert len([r for r in caplog.records if "could not read" in r.getMessage()]) == 1


def test_the_reader_counts_a_ring_that_wrapped_past_the_last_line_it_read(
    caplog: pytest.LogCaptureFixture,
) -> None:
    rings = Rings(size=1000)
    tail = ring_tail(rings, io.StringIO())
    try:
        rings.log("0xa", other(1, "0xa", "first"))
        tail.catch_up()
        for round in range(2):  # the ring is full of lines it has not seen, twice
            for i in range(20):
                rings.log("0xa", other(10 + round * 100 + i, "0xa", f"line {i:<30}"))
            assert len(rings.threads["0xa"]) > 900
            tail.catch_up()
    finally:
        tail.close()
    assert tail.lost == 2
    assert len([r for r in caplog.records if "lost" in r.getMessage()]) == 1  # warned once


def test_the_reader_counts_no_loss_for_a_new_thread_that_reuses_a_pointer() -> None:
    rings, echo = Rings(size=1000), io.StringIO()
    tail = ring_tail(rings, echo)
    try:
        rings.log("0xa", other(1, "0xa", "old thread"))
        tail.catch_up()
        rings.threads["0xa"] = ""  # its ring timed out
        rings.log("0xa", other(2, "0xa", "new thread"))  # the same pointer, other lines
        tail.catch_up()
    finally:
        tail.close()
    assert tail.lost == 0
    assert echo.getvalue().count("new thread") == 1


# -- the feature -- #


def test_perf_needs_the_tracers_from_before_gstreamer_initialised(
    Gst: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    if any(t.__gtype__.name == "GstLatencyTracer" for t in Gst.tracing_get_active_tracers()):
        pytest.skip("the tracer is active in this process")
    for key in ("GST_TRACERS", "GST_DEBUG", "GST_DEBUG_FILE", "GST_DEBUG_NO_COLOR"):
        monkeypatch.setenv(key, os.environ.get(key, ""))  # `prepare` sets them: restored
    with pytest.raises(FeatureError, match="'latency', 'stats', but .* features=\\['perf'\\]"):
        Player.from_description("fakesrc ! fakesink", features=["perf"])


BUILT_FIRST = textwrap.dedent("""
    import json
    import gi
    gi.require_version("Gst", "1.0")
    from gi.repository import Gst
    from mixtape import Player
    from mixtape.exceptions import FeatureError
    from mixtape.features.perf.collect import prepare

    prepare()  # what `Player.from_description` does before it initialises GStreamer
    Gst.init(None)
    pipeline = Gst.parse_launch("videotestsrc num-buffers=3 ! queue name=q ! fakesink")
    try:
        Player(pipeline, features=["perf"])
    except FeatureError as exc:
        print(json.dumps(str(exc)))
""")


def test_perf_refuses_a_pipeline_built_before_its_log() -> None:
    done = subprocess.run(
        [sys.executable, "-c", BUILT_FIRST],
        capture_output=True,
        text=True,
        timeout=30,
        env=run_env(),
    )
    assert done.returncode == 0, done.stderr
    message = json.loads(done.stdout.splitlines()[-1])
    assert "no record of the creation of 'fakesink0', 'pipeline0', 'q', 'videotestsrc0'" in message
    assert "Player.from_description" in message


RENAMED = textwrap.dedent("""
    import json
    import gi
    gi.require_version("Gst", "1.0")
    from gi.repository import Gst
    from mixtape.features.perf import _types
    from mixtape.features.perf.collect import Collector, prepare

    prepare()
    Gst.init(None)
    early = Gst.ElementFactory.make("fakesink", "early")  # before the log: no record
    collector = Collector.get()
    unknown = collector.unknown(_types([early]), ["early"])

    # as glimagesinkbin makes its sink: created as `identity0`, then renamed
    pipeline = Gst.Pipeline.new("p")
    src = Gst.ElementFactory.make("fakesrc", "src")
    src.set_property("num-buffers", 3)
    renamed = Gst.ElementFactory.make("identity")
    created = renamed.get_name()
    renamed.set_name("renamed")
    sink = Gst.ElementFactory.make("fakesink", "sink")
    for element in (src, renamed, sink):
        pipeline.add(element)
    Gst.Element.link_many(src, renamed, sink)
    elements = [early, src, renamed, sink]
    found = collector.unknown(_types(elements), ["renamed", "src", "sink"])

    subscription = collector.start()
    pipeline.set_state(Gst.State.PLAYING)
    pipeline.get_bus().timed_pop_filtered(10 * Gst.SECOND, Gst.MessageType.EOS)
    pipeline.set_state(Gst.State.NULL)
    samples, counts = subscription.take()
    print(json.dumps({"unknown": unknown, "found": found, "created": created,
                      "pads": sorted(counts)}))
""")


def test_perf_knows_an_element_that_was_renamed_after_its_creation() -> None:
    """glimagesinkbin creates its sink as `glimagesink0` and renames it `sink`: perf refused
    `inspect --feature perf "videotestsrc ! glimagesink"`, with no record of `sink`."""
    done = subprocess.run(
        [sys.executable, "-c", RENAMED],
        capture_output=True,
        text=True,
        timeout=30,
        env=run_env(),
    )
    assert done.returncode == 0, done.stderr
    result = json.loads(done.stdout.splitlines()[-1])
    assert result["created"] == "identity0"
    assert result["unknown"] == ["early"]  # made before the log: still unknown
    assert result["found"] == []
    assert result["pads"] == ["renamed:src", "src:src"]  # the live name, not `identity0`


def run_env() -> dict[str, str]:
    unset = ("GST_TRACERS", "GST_DEBUG", "GST_DEBUG_FILE")
    return {key: value for key, value in os.environ.items() if key not in unset}


def test_mixtape_run_writes_the_artifacts(tmp_path: Path, Gst: Any) -> None:
    out, temp = tmp_path / "out", tmp_path / "temp"
    temp.mkdir()
    # the files of `write-log` a killed process left behind are removed, a live one's kept
    gone = subprocess.Popen([sys.executable, "-c", ""])
    gone.wait()
    left = temp / f"mixtape-perf-{gone.pid}-queue-levels-x.csv"
    live = temp / f"mixtape-perf-{os.getpid()}-queue-levels-x.csv"
    left.touch()
    live.touch()
    pipeline = "videotestsrc num-buffers=30 ! video/x-raw,width=64,height=48 ! queue ! fakesink"
    done = subprocess.run(
        [sys.executable, "-m", "mixtape", "run", pipeline, "--feature", f"perf,out={out}"],
        capture_output=True,
        text=True,
        timeout=30,
        env={**run_env(), "TMPDIR": str(temp)},
    )
    assert done.returncode == 0, done.stderr
    assert "GST_TRACER" not in done.stderr  # its log is read, not shown
    assert list(temp.iterdir()) == [live]  # the files the rust tracers wrote to are gone
    for name in ("samples.jsonl", "windows.jsonl", "element.latency.csv", "pad.buffers.csv"):
        assert (out / name).stat().st_size > 0, name
    summary = json.loads((out / "summary.json").read_text())
    assert summary["pipeline"] == pipeline and summary["windows"] >= 1
    assert summary["format_version"] == 1 and summary["lost"] == 0
    metrics = summary["metrics"]
    # perf's own threads, which read the log and write the windows, are not the pipeline's;
    # in a run this short the pipeline's threads may be gone before a window counts them
    threads = metrics.get("thread.cpu", {"subjects": {}})["subjects"]
    assert not any(s.startswith("mixtape-perf") for s in threads)
    assert metrics["element.latency"]["subjects"]["queue0"]["n"] == 30
    assert metrics["pipeline.latency"]["subjects"]["videotestsrc0→fakesink0"]["n"] == 30
    assert metrics["process.cpu"]["unit"] == "%"
    if rust_tracers(Gst):
        assert summary["tracers"][2:] == ["queue-levels", "buffer-lateness", "pad-push-timings"]
        assert metrics["queue.fill"]["subjects"]["queue0"]["max"] > 0
    else:
        assert summary["tracers"] == ["latency(flags=element+pipeline)", "stats"]
    assert {(link["source"], link["sink"]) for link in summary["graph"]["links"]} == {
        ("videotestsrc0", "capsfilter0"),
        ("capsfilter0", "queue0"),
        ("queue0", "fakesink0"),
    }
    # the report: one page with all it needs, which fetches nothing
    report = (out / "report.html").read_text()
    assert "uPlot" in report and "function renderGraph(" in report
    assert "function createPreview(" not in report  # it watches a running player, not a run
    banner = "/*! https://github.com/leeoniya/uPlot (v1.6.32) */"  # its MIT credit, a comment
    assert banner in report
    assert '"element.latency"' in report and "queue0" in report  # the run, inlined
    assert "default-src 'none'" in report
    assert not re.search(r"https?://|\b(src|href)\s*=|@import|url\(", report.replace(banner, ""))


def test_a_gst_debug_file_gets_the_other_lines_and_not_the_tracers(tmp_path: Path) -> None:
    log = tmp_path / "gst-%p.log"
    pipeline = "videotestsrc num-buffers=10 ! fakesink"
    with subprocess.Popen(
        [sys.executable, "-m", "mixtape", "run", pipeline, "--feature", "perf"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env={**run_env(), "GST_DEBUG": "GST_STATES:4", "GST_DEBUG_FILE": str(log)},
    ) as done:
        _, stderr = done.communicate(timeout=30)
    assert done.returncode == 0, stderr
    # GStreamer opened it, with the process id. Not any gst-*.log: when the registry is out of
    # date, GStreamer's plugin scanner, a child process, opens a log of its own.
    text = (tmp_path / f"gst-{done.pid}.log").read_text()
    assert "GST_STATES" in text and "GST_TRACER" not in text
    assert "GST_STATES" not in stderr


MISSING = "filesrc location=/nonexistent ! fakesink"
GST_LINE = re.compile(r"^\d+:\d\d:\d\d\.\d{9} ", re.MULTILINE)

LOGGER_GONE = textwrap.dedent(f"""
    import sys
    import gi
    gi.require_version("Gst", "1.0")
    from gi.repository import Gst
    from mixtape.cli import main
    from mixtape.features.perf.collect import prepare

    prepare()
    Gst.init(None)
    # as sentry-gst does when GStreamer prints nothing: it removes the default logger and raises
    # the threshold for a logger of its own
    Gst.debug_remove_log_function(None)
    Gst.debug_set_default_threshold(Gst.DebugLevel.WARNING)
    sys.exit(main(["run", "--feature", "perf", "{MISSING}"]))
""")


def test_perf_echoes_nothing_when_the_default_logger_was_gone() -> None:
    """It printed the WARNING lines the other code raised the threshold for, to stderr."""
    done = subprocess.run(
        [sys.executable, "-c", LOGGER_GONE],
        capture_output=True,
        text=True,
        timeout=30,
        env=run_env(),
    )
    assert done.returncode == 1, done.stderr
    assert "error: filesrc0: Resource not found." in done.stderr
    assert not GST_LINE.search(done.stderr), done.stderr


def test_perf_leaves_out_the_warnings_of_errors_its_stats_tracer_cannot_write() -> None:
    """`stats` records each bus message, and GStreamer warns that it cannot write the GError
    of an error message: perf ignores those records, and the warnings were its own noise."""
    done = subprocess.run(
        [sys.executable, "-m", "mixtape", "run", "--feature", "perf", MISSING],
        capture_output=True,
        text=True,
        timeout=30,
        env={**run_env(), "GST_DEBUG": "2"},
    )
    assert done.returncode == 1, done.stderr
    assert "gst_file_src_start" in done.stderr  # what GST_DEBUG asked for
    assert "GError" not in done.stderr


def test_a_short_last_window_has_no_rates(tmp_path: Path) -> None:
    """The fraction of a second between the last poll and the stop gave the CPU of a few
    milliseconds, which made `perf compare` flag threads like `asyncio_0` at 80%."""
    out = tmp_path / "out"
    pipeline = (
        "videotestsrc is-live=true num-buffers=36 ! video/x-raw,width=64,height=48,"
        "framerate=30/1 ! fakesink"
    )
    done = subprocess.run(
        [sys.executable, "-m", "mixtape", "run", pipeline, "--feature", f"perf,out={out}"],
        capture_output=True,
        text=True,
        timeout=30,
        env=run_env(),
    )
    assert done.returncode == 0, done.stderr
    windows = [json.loads(line) for line in (out / "windows.jsonl").read_text().splitlines()]
    first, *rest = windows
    assert "process.cpu" in first["metrics"], windows
    assert any(w["end"] - w["start"] < 0.5e9 for w in rest), windows  # the stop's
    for each in rest:
        short = each["end"] - each["start"] < 0.5e9
        rated = {"process.cpu", "thread.cpu", "pad.buffers"} & each["metrics"].keys()
        assert not rated if short else "process.cpu" in rated, each


@pytest.mark.parametrize("name", ["</script><b>", "<!--<script>"])
def test_the_report_keeps_markup_in_names_as_data(name: str) -> None:
    from mixtape.perf.report import render

    summary: dict[str, Any] = {"pipeline": f'textoverlay text="{name}" ! fakesink', "metrics": {}}
    windows = [{"start": 0, "end": 1, "metrics": {"element.latency": {name: {"n": 1}}}}]
    page = render(summary, windows)
    data = page.split('<script type="application/json" id="run">', 1)[1].split("</script>", 1)[0]
    assert "<" not in data  # nothing in it can end or reopen its script element
    assert json.loads(data) == {"summary": summary, "windows": windows}


SUMMARY_SCRIPT = textwrap.dedent("""
    import asyncio, json
    from mixtape import Player

    async def main():
        player = Player.from_description(
            "videotestsrc is-live=true ! video/x-raw,width=64,height=48 ! queue name=q "
            "! fakesink name=sink",
            features=["perf,interval=0.2"],
        )
        assert player.get("perf.summary") is None
        async with player:
            events = player.events()
            await player.play()
            async for event in events:
                if getattr(event, "path", None) == "perf.summary" and event.value["metrics"].get(
                    "element.latency"
                ):
                    break
            published = event.value
        print(json.dumps({"published": published, "after": player.get("perf.summary")}))

    asyncio.run(main())
""")


def test_perf_publishes_the_summary_while_running() -> None:
    """In a process of its own: tracers exist only when GStreamer initialises with them."""
    done = subprocess.run(
        [sys.executable, "-c", SUMMARY_SCRIPT],
        capture_output=True,
        text=True,
        timeout=30,
        env=run_env(),
    )
    assert done.returncode == 0, done.stderr
    result = json.loads(done.stdout.splitlines()[-1])
    published = result["published"]
    assert 0 < published["end"] - published["start"] < 1e9
    metrics = published["metrics"]
    assert metrics["element.latency"]["q"]["n"] >= 1
    assert metrics["pad.buffers"]["q:src"]["last"] > 0  # the queue pushed: per second
    assert "process" in metrics["process.cpu"]
    assert result["after"] is None
