"""`mixtapesink`: `ensure_init` loads the plugin of `mixtape[sink]`, so it needs no
GST_PLUGIN_PATH, and `/api/streams/{element}` pipes its stream to a browser."""

import asyncio
import contextlib
import importlib
import importlib.util
import json
import os
import subprocess
import sys
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import pytest
import websockets
from websockets.exceptions import ConnectionClosed, InvalidStatus
from websockets.typing import Origin

from mixtape import Player
from mixtape.interfaces.http import serve
from mixtape.player import ensure_init
from tests.doc_samples import SCRUBBED
from tests.examples import EXAMPLES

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


# -- watching a mixtapesink: /api/streams/{element} -- #

CONFIG, VIDEO, AUDIO = 0, 1, 2
LIVE = (
    "videotestsrc is-live=true ! video/x-raw,width=320,height=240,framerate=30/1 "
    "! mixtapesink name=s audiotestsrc is-live=true ! s."
)
TEE = "videotestsrc name=v is-live=true ! tee name=t ! queue name=q ! fakesink"


def unavailable(reason: str) -> None:
    """Skip the test; with MIXTAPE_REQUIRE_ALL=1 (CI) fail it, as the doc samples do."""
    if os.environ.get("MIXTAPE_REQUIRE_ALL") == "1":
        pytest.fail(reason, pytrace=False)
    pytest.skip(reason)


@pytest.fixture
def sink(Gst: Any) -> None:
    ensure_init()
    if Gst.ElementFactory.find("mixtapesink") is None:
        unavailable("needs the GStreamer element mixtapesink")


@contextlib.asynccontextmanager
async def watching(description: str) -> AsyncIterator[tuple[Player, str]]:
    """A playing player, served: it and the URL of its streams, to which an element's key is
    added."""
    player = Player.from_description(description)
    async with player, serve(player, "127.0.0.1", 0) as listening:
        await asyncio.wait_for(player.play(), 10)
        yield player, f"ws://127.0.0.1:{listening.port}/api/streams"


async def messages(ws: Any, done: Callable[[list[bytes]], bool]) -> list[bytes]:
    """The messages up to the first moment `done` takes them."""
    seen: list[bytes] = []
    while not done(seen):
        message = await asyncio.wait_for(ws.recv(), 10)
        assert isinstance(message, bytes)
        seen.append(message)
    return seen


def of_kind(seen: list[bytes], kind: int) -> list[bytes]:
    return [m for m in seen if m[0] == kind]


def viewers(player: Player, key: str = "s") -> int:
    return int(player.element_keys()[key].get_property("viewers"))


async def viewers_become(player: Player, count: int, key: str = "s") -> None:
    deadline = asyncio.get_running_loop().time() + 5
    while viewers(player, key) != count:
        assert asyncio.get_running_loop().time() < deadline, f"{viewers(player, key)} viewers"
        await asyncio.sleep(0.02)


def decoded_size(Gst: Any, access_unit: bytes) -> tuple[int, int] | str:
    """The size of the picture GStreamer decodes from one H.264 access unit, or why none.

    A software decoder when there is one: VideoToolbox's vtdec (GStreamer 1.28) can lose a
    lone frame at EOS, as its drain pauses the output loop it just resumed before the loop
    pushed the frame ("No valid frames decoded before end of stream", under load). This
    checks the sink's stream, not the Mac's decoder."""
    decoder = next((d for d in ("avdec_h264", "openh264dec") if Gst.ElementFactory.find(d)), None)
    pipeline = Gst.parse_launch(
        "appsrc name=in caps=video/x-h264,stream-format=byte-stream,alignment=au "
        f"! h264parse ! {decoder or 'decodebin'} ! appsink name=out sync=false"
    )
    try:
        pipeline.set_state(Gst.State.PLAYING)
        pipeline.get_by_name("in").emit("push-buffer", Gst.Buffer.new_wrapped(access_unit))
        pipeline.get_by_name("in").emit("end-of-stream")
        sample = pipeline.get_by_name("out").emit("try-pull-sample", 5 * Gst.SECOND)
        if sample is None:
            error = pipeline.get_bus().pop_filtered(Gst.MessageType.ERROR)
            return error.parse_error()[0].message if error else "no frame in 5 s"
        caps = sample.get_caps().get_structure(0)
        return caps.get_value("width"), caps.get_value("height")
    finally:
        pipeline.set_state(Gst.State.NULL)


@pytest.mark.asyncio
async def test_a_viewer_gets_h264_and_opus(Gst: Any, sink: None) -> None:
    if not Gst.ElementFactory.find("h264parse") or not Gst.ElementFactory.find("decodebin"):
        unavailable("needs the GStreamer elements h264parse and decodebin")
    async with watching(LIVE) as (player, url):
        async with websockets.connect(f"{url}/s") as ws:
            seen = await messages(
                ws, lambda m: len(of_kind(m, VIDEO)) >= 1 and len(of_kind(m, AUDIO)) >= 3
            )
            assert viewers(player) == 1
            assert seen[0][0] == CONFIG and json.loads(seen[0][1:])["protocol"] == 1
            # a config comes again as a track becomes known: the video's is before its frames
            before = seen[: seen.index(of_kind(seen, VIDEO)[0])]
            config = json.loads(of_kind(before, CONFIG)[-1][1:])
            assert config["protocol"] == 1 and config["video"]["codec"].startswith("avc1.")
            # baseline, main or high, which browsers decode: x264enc alone picks High 4:4:4
            assert config["video"]["codec"][5:7] in {"42", "4d", "64"}
            assert (config["video"]["width"], config["video"]["height"]) == (320, 240)
            assert json.loads(of_kind(seen, CONFIG)[-1][1:])["audio"]["codec"] == "opus"
            first = of_kind(seen, VIDEO)[0]
            assert first[1] & 1  # a viewer's first video message is a key frame
            assert all(len(m) > 14 for m in seen[1:])  # a header and a payload
            payload = first[14:]
            nals = {
                b[0] & 0x1F for b in payload.replace(b"\0\0\1", b"\0\0\0\1").split(b"\0\0\0\1")[1:]
            }
            assert {5, 7, 8} <= nals  # an IDR slice, with its SPS and PPS
            assert await asyncio.to_thread(decoded_size, Gst, payload) == (320, 240)


@pytest.mark.asyncio
async def test_a_viewer_can_ask_for_jpeg(Gst: Any, sink: None) -> None:
    async with watching(LIVE) as (_, url):
        async with websockets.connect(f"{url}/s?video=jpeg&audio=0") as ws:
            seen = await messages(ws, lambda m: len(of_kind(m, VIDEO)) >= 2)
            assert seen[0][0] == CONFIG
            config = json.loads(of_kind(seen, CONFIG)[-1][1:])
            assert config["video"]["codec"] == "jpeg" and config["audio"] is None
            assert not of_kind(seen, AUDIO)
            for frame in of_kind(seen, VIDEO):
                assert frame[1] & 1 and frame[14:17] == b"\xff\xd8\xff"  # each one a JPEG


@pytest.mark.asyncio
async def test_a_stream_is_refused_with_its_reason(Gst: Any, sink: None) -> None:
    async with watching(LIVE + " videotestsrc name=v is-live=true ! fakesink") as (_, url):
        for path, reason in [
            ("/nope", "Unknown element 'nope'"),
            ("/v", "'v' is not a mixtapesink"),
            ("/s?video=vp9", "Bad video 'vp9': use h264, jpeg, none"),
            ("/" + "x" * 200, ("Unknown element '" + "x" * 200 + "'").encode()[:123].decode()),
        ]:  # a close reason has at most 123 bytes
            async with websockets.connect(url + path) as ws:
                with pytest.raises(ConnectionClosed):
                    await asyncio.wait_for(ws.recv(), 5)
                assert (ws.close_code, ws.close_reason) == (1008, reason), path


@pytest.mark.asyncio
async def test_a_stream_checks_the_origin_as_the_events_do(Gst: Any, sink: None) -> None:
    async with watching(LIVE) as (player, url):
        with pytest.raises(InvalidStatus) as refused:
            async with websockets.connect(f"{url}/s", origin=Origin("http://evil.example")):
                pass
        assert refused.value.response.status_code == 403
        assert viewers(player) == 0  # it never reached the element
        host = url.removeprefix("ws://").split("/")[0]
        async with websockets.connect(f"{url}/s", origin=Origin(f"http://{host}")) as ws:
            await messages(ws, lambda m: len(m) >= 1)


def test_connect_is_no_command(Gst: Any, sink: None) -> None:
    """Its socket would stay open, with an encoder running for it: the page offered it."""
    commands = Player.from_description("videotestsrc ! mixtapesink name=s").describe().commands
    assert not [name for name in commands if name.startswith("s.")]


@pytest.mark.asyncio
async def test_a_viewer_that_leaves_is_dropped_by_the_element(Gst: Any, sink: None) -> None:
    async with watching(LIVE) as (player, url):
        async with websockets.connect(f"{url}/s") as ws, websockets.connect(f"{url}/s") as other:
            await messages(ws, lambda m: len(m) >= 2)
            await messages(other, lambda m: len(m) >= 2)
            await viewers_become(player, 2)
        await viewers_become(player, 0)


@pytest.mark.asyncio
async def test_a_stream_ends_with_1001_when_the_element_stops(Gst: Any, sink: None) -> None:
    async with watching(LIVE) as (player, url):
        async with websockets.connect(f"{url}/s") as ws:
            await messages(ws, lambda m: len(m) >= 2)
            await asyncio.wait_for(player.stop(), 10)
            with pytest.raises(ConnectionClosed):
                await messages(ws, lambda m: False)
            assert ws.close_code == 1001


@pytest.mark.asyncio
async def test_a_sink_added_while_playing_can_be_watched(Gst: Any, sink: None) -> None:
    async with watching(TEE) as (player, url):
        keys = await asyncio.wait_for(
            player.branch("t", "queue name=bq ! video/x-raw,width=160 ! mixtapesink name=late"), 10
        )
        assert "late" in keys
        async with websockets.connect(f"{url}/late?video=jpeg") as ws:
            seen = await messages(ws, lambda m: len(of_kind(m, VIDEO)) >= 1)
            assert json.loads(of_kind(seen, CONFIG)[-1][1:])["video"]["width"] == 160
            await viewers_become(player, 1, "late")
        await viewers_become(player, 0, "late")


@pytest.mark.asyncio
@pytest.mark.covers("studio_preview:player")
async def test_the_studio_preview_streams_both_sinks_with_the_studios_controls(
    Gst: Any, sink: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.syspath_prepend(str(EXAMPLES))
    studio = importlib.import_module("studio_preview").StudioPreview
    player = studio.from_description(studio.description)
    async with player, serve(player, "127.0.0.1", 0) as listening:
        await asyncio.wait_for(player.play(), 10)
        spec = player.describe()
        assert {"show", "mirror"} <= set(spec.commands) and "gain" in spec.properties
        url = f"ws://127.0.0.1:{listening.port}/api/streams"
        for key, width, height in [("screen", 640, 360), ("thumb", 160, 120)]:
            async with websockets.connect(f"{url}/{key}?video=jpeg") as ws:
                seen = await messages(ws, lambda m: len(of_kind(m, VIDEO)) >= 1)
                video = json.loads(of_kind(seen, CONFIG)[-1][1:])["video"]
                assert (video["width"], video["height"]) == (width, height), key
        async with websockets.connect(f"{url}/screen") as ws:  # the tone is the screen's sound
            await messages(ws, lambda m: len(of_kind(m, AUDIO)) >= 1)


def run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "mixtape", "run", *args],
        capture_output=True,
        text=True,
        timeout=60,
        # Debug output and tracers another test of the process set would print to stderr.
        env={k: v for k, v in os.environ.items() if k not in SCRUBBED},
    )


def test_run_warns_once_that_nothing_can_watch_a_sink(Gst: Any, sink: None) -> None:
    pipeline = "videotestsrc num-buffers=30 ! mixtapesink"
    without = run_cli(pipeline)
    assert without.returncode == 0, without.stderr
    assert without.stderr.splitlines() == [
        "warning: mixtapesink 'mixtapesink0' has no viewer without --http: its stream is dropped"
    ]
    served = run_cli("--http", "127.0.0.1:0", "--timeout", "2", pipeline)  # stops after 2 s
    assert "Serving on" in served.stderr and "warning" not in served.stderr, served.stderr
