"""The assistant of `mixtape run --http PORT --assistant MODEL`, with a scripted model: no
network, no API key. The pipelines are live and play."""

import asyncio
import contextlib
import io
import json
import logging
import subprocess
import sys
import textwrap
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx
import pytest
import websockets

pytest.importorskip("pydantic_ai")

from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from mixtape import Player, command
from mixtape.features.perf.reader import RingTail
from mixtape.interfaces.assistant import Assistant
from mixtape.interfaces.assistant.agent import overview
from mixtape.interfaces.assistant.api import RESULT_CAP, approval_reason, cap, refusal
from mixtape.interfaces.assistant.logs import BUDGET, TEXT_CAP, LogStore, parse_levels
from mixtape.interfaces.http import create_app, serve
from tests.test_perf import Rings, other, ring_tail, run_env

LIVE = "videotestsrc is-live=true ! queue name=q ! fakesink"

Step = str | tuple[str, dict[str, Any]]
"""What the scripted model answers to one request: text, or a call of a tool with its args"""


class Script:
    """A model that answers each request with the next step, and keeps what it was sent."""

    def __init__(self, *steps: Step) -> None:
        self.steps = list(steps)
        self.seen: list[list[ModelMessage]] = []
        self.model = FunctionModel(stream_function=self._stream)

    async def _stream(self, messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[Any]:
        self.seen.append(messages)
        step = self.steps.pop(0)
        if isinstance(step, str):
            yield step
        else:
            name, args = step
            call = DeltaToolCall(name, json.dumps(args), tool_call_id=f"call-{len(self.seen)}")
            yield {0: call}

    def last_sent(self) -> str:
        """What the model was sent last, as text: the results of the tools it called."""
        return repr(self.seen[-1][-1])


class Chat:
    def __init__(
        self, player: Player, assistant: Assistant, url: str, rings: Rings, tail: RingTail
    ) -> None:
        self.player = player
        self.assistant = assistant
        self.url = url
        self.ws_url = url.replace("http://", "ws://").rstrip("/") + "/api/assistant/chat"
        self.rings = rings
        self.tail = tail


@contextlib.asynccontextmanager
async def chatting(player: Player, script: Script) -> AsyncIterator[Chat]:
    """Serve `player`, playing, with an assistant on `script`, which reads fake rings."""
    rings = Rings()
    tail = ring_tail(rings, None)
    assistant = Assistant(player, script.model, tail=tail)
    try:
        async with player, serve(player, "127.0.0.1", 0, assistant=assistant) as listening:
            await player.play()
            yield Chat(player, assistant, listening.url, rings, tail)
    finally:
        tail.close()


async def message(ws: Any) -> dict[str, Any]:
    return json.loads(await asyncio.wait_for(ws.recv(), 10))


async def until(ws: Any, accept: Callable[[dict[str, Any]], bool]) -> list[dict[str, Any]]:
    seen = []
    while True:
        seen.append(await message(ws))
        if accept(seen[-1]):
            return seen


def of_type(kind: str) -> Callable[[dict[str, Any]], bool]:
    return lambda m: m["type"] == kind


async def prompt(ws: Any, text: str) -> None:
    await ws.send(json.dumps({"type": "prompt", "text": text}))


@pytest.mark.asyncio
async def test_a_turn_reads_an_element_sets_a_property_and_undo_sets_it_back(Gst: Any) -> None:
    script = Script(
        ("api", {"method": "GET", "path": "/api/elements/q"}),
        ("api", {"method": "PATCH", "path": "/api/elements/q", "body": {"max-size-buffers": 7}}),
        "Set q.max-size-buffers from 200 to 7.",
    )
    player = Player.from_description(LIVE, expose_all=True)
    async with chatting(player, script) as chat, websockets.connect(chat.ws_url) as ws:
        hello = await message(ws)
        assert hello == {"type": "hello", "model": chat.assistant.model, "changes": 0}
        await player.set("q.max-size-bytes", 1000)  # the user's own: no undo of the assistant's
        await prompt(ws, "Make the queue smaller")
        turn = await until(ws, of_type("done"))
        if not any(m["type"] == "changes" for m in turn):  # sent as the history changes
            turn += await until(ws, of_type("changes"))
        assert [m for m in turn if m["type"] == "changes"] == [{"type": "changes", "count": 1}]
        turn = [m for m in turn if m["type"] != "changes"]
        kinds = [m["type"] for m in turn]
        assert kinds == ["tool_call", "tool_result", "tool_call", "tool_result", "text", "done"]
        read, patch = turn[1], turn[3]
        assert turn[0]["args"] == {"method": "GET", "path": "/api/elements/q"}
        assert read["outcome"] == "success"
        assert json.loads(read["content"])["max-size-buffers"] == 200
        assert patch["outcome"] == "success"
        assert turn[4]["delta"] == "Set q.max-size-buffers from 200 to 7."
        assert turn[5]["usage"]["requests"] == 3
        assert player.get("q.max-size-buffers") == 7
        # the origin reaches the app's handling, in a task of its own
        changes = [(c.label, c.origin) for c in player.history.changes]
        assert changes == [("set q.max-size-bytes", None), ("set q.max-size-buffers", "assistant")]
        async with httpx.AsyncClient(base_url=chat.url) as client:
            info = (await client.get("/api/assistant")).json()
        assert info == {"model": chat.assistant.model, "changes": 1}

        await ws.send(json.dumps({"type": "undo"}))
        undo = await until(ws, of_type("undone"))
        if not any(m["type"] == "changes" for m in undo):
            undo += await until(ws, of_type("changes"))
        assert sorted(undo, key=lambda m: m["type"]) == [
            {"type": "changes", "count": 0},
            {"type": "undone", "changes": [{"label": "set q.max-size-buffers"}]},
        ]
        assert player.get("q.max-size-buffers") == 200
        assert player.get("q.max-size-bytes") == 1000
        changes = [(c.label, c.origin) for c in player.history.changes]
        assert changes == [("set q.max-size-bytes", None)]
        assert player.history.position == 1
        assert player.get("state") == "playing"


@pytest.mark.asyncio
async def test_a_command_that_stops_the_pipeline_waits_for_the_users_approval(Gst: Any) -> None:
    stop = ("api", {"method": "POST", "path": "/api/commands/stop"})
    script = Script(stop, "It keeps playing.", stop, "Stopped.")
    player = Player.from_description(LIVE, expose_all=True)
    async with chatting(player, script) as chat, websockets.connect(chat.ws_url) as ws:
        await message(ws)  # hello
        await prompt(ws, "Stop it")
        asked = await until(ws, of_type("approval"))
        approval = asked[-1]
        assert approval["name"] == "api"
        assert approval["args"] == {"method": "POST", "path": "/api/commands/stop"}
        assert approval["reason"].startswith("Run the command 'stop': Set the pipeline to NULL")
        await ws.send(json.dumps({"type": "approve", "id": approval["id"], "approved": False}))
        turn = await until(ws, of_type("done"))
        result = next(m for m in turn if m["type"] == "tool_result")
        assert result["outcome"] == "denied"
        assert "The user denied this call." in script.last_sent()
        assert player.get("state") == "playing"

        await prompt(ws, "Stop it, really")
        approval = (await until(ws, of_type("approval")))[-1]
        await ws.send(json.dumps({"type": "approve", "id": approval["id"], "approved": True}))
        turn = await until(ws, of_type("done"))
        result = next(m for m in turn if m["type"] == "tool_result")
        assert result["outcome"] == "success"
        assert player.get("state") == "null"


@pytest.mark.asyncio
async def test_an_element_that_is_not_exposed_is_exposed_without_asking(Gst: Any) -> None:
    player = Player.from_description(LIVE)
    (sink,) = [key for key in player.element_keys() if key.startswith("fakesink")]
    assert "Not exposed (POST /api/commands/expose): " in overview(player)
    assert sink in overview(player).rpartition("Not exposed")[2]
    script = Script(
        ("api", {"method": "GET", "path": f"/api/elements/{sink}"}),
        ("api", {"method": "POST", "path": "/api/commands/expose", "body": {"element": sink}}),
        ("api", {"method": "GET", "path": f"/api/elements/{sink}"}),
        "Read the sink.",
    )
    async with chatting(player, script) as chat, websockets.connect(chat.ws_url) as ws:
        await message(ws)  # hello
        await prompt(ws, "Is the sink in sync?")
        turn = await until(ws, of_type("done"))
        assert "approval" not in [m["type"] for m in turn]
        refused, exposed, read = [m for m in turn if m["type"] == "tool_result"]
        assert refused["content"].startswith("HTTP 404: ")
        assert "/api/commands/expose" in refused["content"]
        assert exposed["outcome"] == "success"
        assert json.loads(read["content"])["sync"] is False
        assert sink not in overview(player).rpartition("Not exposed")[2]


@pytest.mark.asyncio
async def test_a_play_that_starts_the_stream_again_needs_approval(Gst: Any) -> None:
    # at the end of the stream, play starts every source again: a filesink writes its file again
    async with Player.from_description("videotestsrc num-buffers=5 ! fakesink") as player:
        assert approval_reason(player, "POST", "/api/commands/play", None) is None
        await asyncio.wait_for(player.play_until_eos(), 10)
        reason = approval_reason(player, "POST", "/api/commands/play", None)
        assert reason is not None and "again from the start" in reason
        assert "state playing, ended (EOS)" in overview(player)


@pytest.mark.asyncio
async def test_a_change_to_the_topology_needs_approval(Gst: Any) -> None:
    async with Player.from_description("videotestsrc ! fakesink") as player:
        body = {"element": "videoflip", "after": "videotestsrc0"}
        reason = approval_reason(player, "POST", "/api/commands/insert", body)
        assert reason is not None
        assert reason.startswith("Run the command 'insert': Put `element`")
        assert reason.endswith('Arguments: {"element":"videoflip","after":"videotestsrc0"}')


@pytest.mark.asyncio
async def test_a_path_off_the_list_is_refused_and_a_big_result_is_cut(Gst: Any) -> None:
    script = Script(
        ("api", {"method": "GET", "path": "/api/events"}),
        ("api", {"method": "GET", "path": "/api/model"}),
        "Done.",
    )
    player = Player.from_description(LIVE, expose_all=True)
    async with chatting(player, script) as chat, websockets.connect(chat.ws_url) as ws:
        await message(ws)
        await prompt(ws, "Read everything")
        turn = await until(ws, of_type("done"))
        refused, model = [m for m in turn if m["type"] == "tool_result"]
        assert refused["content"].startswith("Refused: this tool does not call GET /api/events.")
        assert f"[cut: showed {RESULT_CAP} of " in script.last_sent()
        assert "ask a narrower path" in script.last_sent()
        assert model["content"].endswith("such as /api/elements/KEY instead of /api/model]")


def test_the_routes_the_tool_calls() -> None:
    assert refusal("GET", "/api/elements/q") is None
    assert refusal("GET", "/openapi.json") is None
    assert refusal("PATCH", "/api/properties") is None
    assert refusal("POST", "/api/commands/stop") is None
    assert refusal("GET", "/api/assistant") is not None
    assert refusal("POST", "/api/elements/q") is not None
    assert refusal("PATCH", "/api/commands/stop") is not None
    assert cap("x" * 10, 10) == "x" * 10
    assert cap("x" * 11, 10).startswith("x" * 10 + "\n[cut: showed 10 of 11 characters;")


@pytest.mark.asyncio
async def test_logs_has_python_records_bus_events_and_gstreamer_lines(Gst: Any) -> None:
    script = Script(("logs", {}), ("logs", {"source": "bus", "match": "paused -> play"}), "Read.")
    player = Player.from_description(LIVE, expose_all=True)
    async with chatting(player, script) as chat, websockets.connect(chat.ws_url) as ws:
        await message(ws)
        logging.getLogger("tests.assistant").warning("hello from python")
        chat.rings.log("0x1", other(1, "0x1", "hello from gstreamer"))
        chat.tail.catch_up()  # the poll, at once
        await prompt(ws, "What happened?")
        turn = await until(ws, of_type("done"))
        every, bus = [m["content"] for m in turn if m["type"] == "tool_result"]
    assert " python WARN tests.assistant: hello from python" in every
    assert " gst WARN cat file.c:1:func:<obj> hello from gstreamer" in every
    assert " bus INFO pipeline state paused -> playing" in every
    assert bus.splitlines()[0].startswith("1 entries matched, showing the last 1, newest last")
    assert bus.splitlines()[1].endswith(" bus INFO pipeline state paused -> playing")


def category(Gst: Any, name: str) -> Any:
    return next(c for c in Gst.debug_get_all_categories() if c.get_name() == name)


@pytest.mark.asyncio
async def test_a_verbose_debug_level_needs_approval_and_goes_back(Gst: Any) -> None:
    states = category(Gst, "GST_PLUGIN_LOADING")
    before = states.get_threshold()
    script = Script(
        ("logs", {"gst_debug": "GST_TRACER:4"}),
        ("logs", {"gst_debug": "*:2"}),
        ("logs", {"gst_debug": "GST_PLUGIN_LOADING:6", "seconds": 0.3, "limit": 1}),
        "Done.",
    )
    player = Player.from_description(LIVE, expose_all=True)
    async with chatting(player, script) as chat, websockets.connect(chat.ws_url) as ws:
        await message(ws)
        await prompt(ws, "Look closer")
        turn = await until(ws, of_type("approval"))
        approval = turn[-1]
        assert approval["reason"].startswith(
            "Raise GStreamer's debug log to GST_PLUGIN_LOADING:6 for 0.3 s"
        )
        await ws.send(json.dumps({"type": "approve", "id": approval["id"], "approved": True}))
        turn += await until(ws, of_type("done"))
        tracer, every, raised = [m["content"] for m in turn if m["type"] == "tool_result"]
        assert tracer.startswith("Refused: 'GST_TRACER' covers GST_TRACER, which perf reads")
        assert every.startswith("Refused: '*' covers GST_TRACER")
        assert raised.startswith("Set GST_PLUGIN_LOADING:6 for 0.3 s")
        assert states.get_threshold() == Gst.DebugLevel.LOG
        assert chat.assistant.levels.raised == {"GST_PLUGIN_LOADING": 6}
        await asyncio.sleep(0.6)
        assert states.get_threshold() == before
        assert chat.assistant.levels.raised == {}


def test_debug_levels_are_parsed() -> None:
    assert parse_levels("queue:5, basesrc:warning") == [("queue", 5), ("basesrc", 2)]
    for bad in ("queue", "queue:11", "queue:loud", "", "a b:1"):
        with pytest.raises(ValueError):
            parse_levels(bad)


class Slow(Player):
    description = LIVE
    cancelled = False

    @command
    async def wait(self, seconds: float = 30.0) -> None:
        """Wait a while."""
        try:
            await asyncio.sleep(seconds)
        except asyncio.CancelledError:
            self.cancelled = True
            raise


@pytest.mark.asyncio
async def test_cancel_stops_a_running_command_and_ends_the_turn(Gst: Any) -> None:
    script = Script(("api", {"method": "POST", "path": "/api/commands/wait"}), "never")
    player = Slow.from_description(Slow.description)
    async with chatting(player, script) as chat, websockets.connect(chat.ws_url) as ws:
        await message(ws)
        await prompt(ws, "Wait")
        approval = (await until(ws, of_type("approval")))[-1]
        await ws.send(json.dumps({"type": "approve", "id": approval["id"], "approved": True}))
        await asyncio.sleep(0.3)  # the command runs
        await prompt(ws, "Another")
        busy = {"type": "error", "detail": "A turn is running: wait, or cancel it"}
        assert await message(ws) == busy
        await ws.send(json.dumps({"type": "cancel"}))
        assert await message(ws) == {"type": "cancelled"}
        assert player.cancelled
        assert player.get("state") == "playing"


@pytest.mark.asyncio
async def test_a_cancel_right_after_the_prompt_ends_the_turn(Gst: Any) -> None:
    script = Script("Hello.")
    player = Player.from_description(LIVE)
    async with chatting(player, script) as chat, websockets.connect(chat.ws_url) as ws:
        await message(ws)
        await prompt(ws, "Hi")
        await ws.send(json.dumps({"type": "cancel"}))
        assert (await until(ws, of_type("cancelled")))[-1] == {"type": "cancelled"}
        await prompt(ws, "Hi again")
        assert (await until(ws, of_type("done")))[-1]["type"] == "done"


@pytest.mark.asyncio
async def test_a_model_error_ends_the_turn_not_the_chat(Gst: Any) -> None:
    script = Script()  # no step: the model raises
    player = Player.from_description(LIVE)
    async with chatting(player, script) as chat, websockets.connect(chat.ws_url) as ws:
        await message(ws)
        await prompt(ws, "Hello")
        error = await message(ws)
        assert error["type"] == "error"
        assert "pop from empty list" in error["detail"]
        await ws.send("not json")
        assert (await message(ws))["detail"].startswith("Invalid message:")


def test_the_ring_tail_gives_its_listeners_the_other_lines() -> None:
    rings, got = Rings(), list[str]()
    tail = RingTail(None, rings, size=rings.size, poll=3600)  # no echo: listeners still get them
    try:
        tail.add_listener(got.extend)
        rings.log("0xa", other(1, "0xa", "first"))
        tail.catch_up()
        tail.remove_listener(got.extend)
        rings.log("0xa", other(2, "0xa", "second"))
        tail.catch_up()
    finally:
        tail.close()
    assert got == [other(1, "0xa", "first")]


def test_the_store_reads_continued_lines_and_caps_the_text() -> None:
    store = LogStore()
    store.add_gst_lines([other(1, "0xa", "multi"), "line", "x" * 600])
    start = "cat file.c:1:func:<obj> multi\nline\n"
    text = store.query("gst")
    kept = "x" * (TEXT_CAP - len(start))
    assert text.splitlines()[1].endswith(" gst WARN cat file.c:1:func:<obj> multi | line | " + kept)


def test_the_store_answers_the_newest_entries_within_its_budget() -> None:
    store = LogStore()
    for n in range(200):
        store.add("python", 2, f"{n:03} " + "x" * 400)
    store.add("python", 2, "(A+)+$ is no pattern")
    text = store.query(limit=200)
    lines = text.splitlines()
    assert len(text) <= BUDGET + len(lines[0]) + 1
    assert lines[0].startswith(f"201 entries matched, showing the last {len(lines) - 1},")
    assert lines[-1].endswith("(A+)+$ is no pattern") and 30 < len(lines) < 50
    assert store.query(match="(a+)+$").splitlines()[0].startswith("1 entries matched")


def test_a_reset_debug_level_leaves_perfs_tracer_level() -> None:
    """In a process of its own, as perf's collector sets it: a wildcard of the user's
    GST_DEBUG, set again on the reset, does not lower GST_TRACER."""
    script = textwrap.dedent("""
        import asyncio
        from mixtape.interfaces.assistant.logs import Gst
        from mixtape.interfaces.assistant.logs import DebugLevels, _tracer_level

        async def main():
            Gst.init(None)
            Gst.debug_set_threshold_for_name("GST_TRACER", Gst.DebugLevel.TRACE)
            levels = DebugLevels()
            levels.set([("queue", 4)], 0.05)
            await asyncio.sleep(0.2)
            after_timer = _tracer_level()
            levels.set([("queue", 4)], 10)
            levels.close()
            print(after_timer.value_nick, _tracer_level().value_nick)

        asyncio.run(main())
    """)
    done = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        timeout=15,
        env={**run_env(), "GST_DEBUG": "*:2"},
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.split() == ["trace", "trace"]


@pytest.mark.asyncio
async def test_the_assistant_is_served_only_on_loopback(Gst: Any) -> None:
    player = Player.from_description(LIVE)
    assistant = Assistant(player, Script().model)  # not started: it reads no tail
    with pytest.raises(ValueError, match="only on a loopback address"):
        create_app(player, host="0.0.0.0", assistant=assistant)
    with pytest.raises(ValueError, match="with no allowed hosts"):
        create_app(player, allowed_hosts=["example.test"], assistant=assistant)
    app = create_app(player)
    transport = httpx.ASGITransport(app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
        response = await client.get("/api/assistant")
    assert response.status_code == 200  # a 404 is a console error on every page
    assert response.json() == {"model": None, "changes": 0}


def test_the_echo_still_gets_the_lines_with_listeners() -> None:
    rings, echo, got = Rings(), io.StringIO(), list[str]()
    tail = ring_tail(rings, echo)
    try:
        tail.add_listener(got.extend)
        rings.log("0xa", other(1, "0xa", "both"))
        tail.catch_up()
    finally:
        tail.close()
    assert echo.getvalue() == other(1, "0xa", "both") + "\n"
    assert got == [other(1, "0xa", "both")]
