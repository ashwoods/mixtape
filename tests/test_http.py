import asyncio
import importlib.metadata
import json
import math
import queue
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx
import pytest
import pytest_asyncio
import websockets
from pydantic import BaseModel
from websockets.exceptions import InvalidStatus
from websockets.typing import Origin

from mixtape import Player, command, prop
from mixtape.exceptions import MixTapeError
from mixtape.interfaces.http import Listening, create_app, serve
from mixtape.interfaces.http import ws as ws_module
from mixtape.interfaces.http.security import allowed_host_names, check_headers
from mixtape.interfaces.protocol import ws_schema
from tests.players import Feat, Recorder

PIPELINE = "videotestsrc name=src ! queue name=q ! fakesink name=sink"
# its first buffer takes half a second to reach the sink: the sink cannot preroll before the
# pipeline's set_state returns, which is then ASYNC, and `play` waits for the bus
SLOW = "videotestsrc name=src ! identity sleep-time=500000 ! queue name=q ! fakesink name=sink"
COLLIDING = "bin.( name=a queue name=q ! fakesink ) bin.( name=b queue name=q ! fakesink )"


class Served:
    def __init__(self, player: Player, listening: Listening, client: httpx.AsyncClient) -> None:
        self.player = player
        self.client = client
        self.url = listening.url
        self.ws_url = f"ws://127.0.0.1:{listening.port}/api/events"


@pytest_asyncio.fixture
async def served(Gst: Any, request: pytest.FixtureRequest) -> AsyncIterator[Served]:
    player = Player.from_description(getattr(request, "param", PIPELINE))
    async with player, serve(player, "127.0.0.1", 0) as listening:
        async with httpx.AsyncClient(base_url=listening.url) as client:
            yield Served(player, listening, client)


async def message(ws: Any) -> dict[str, Any]:
    return json.loads(await asyncio.wait_for(ws.recv(), 5))


async def snapshot(ws: Any) -> dict[str, dict[str, Any]]:
    """The model, values, graph and history a connection opens with, by type."""
    first = [await message(ws) for _ in range(4)]
    assert [m["type"] for m in first] == ["model", "values", "graph", "history"]
    return {m["type"]: m[m["type"]] for m in first}


async def until(ws: Any, accept: Callable[[dict[str, Any]], bool]) -> list[dict[str, Any]]:
    """The messages up to and including the first one `accept` takes."""
    seen = []
    while True:
        seen.append(await message(ws))
        if accept(seen[-1]):
            return seen


@pytest.mark.asyncio
async def test_model_and_page(served: Served) -> None:
    response = await served.client.get("/api/model")
    assert response.status_code == 200
    assert response.json() == served.player.describe().model_dump(mode="json")
    assert "schema" in response.json()["elements"]["src"]["properties"]["pattern"]
    graph = (await served.client.get("/api/graph")).json()
    assert [(link["source"], link["sink"]) for link in graph["links"]] == [
        ("src", "q"),
        ("q", "sink"),
    ]
    page = await served.client.get("/")
    assert page.status_code == 200 and "/api/events" in page.text
    assert page.headers["x-frame-options"] == "DENY"  # no other site may frame it
    assert page.headers["content-security-policy"] == "frame-ancestors 'none'"


@pytest.mark.asyncio
async def test_the_page_loads_its_shared_code(served: Served) -> None:
    page = (await served.client.get("/")).text
    for name, media_type, has in [
        ("graph.js", "text/javascript", "function renderGraph("),
        ("metrics.js", "text/javascript", '"process.cpu": "%"'),
        ("perf.js", "text/javascript", "function createPerf("),
        ("preview.js", "text/javascript", "function createPreview("),
        ("assistant.js", "text/javascript", "/api/assistant/chat"),
        ("uPlot.iife.min.js", "text/javascript", "uPlot"),
        ("mixtape.css", "text/css", "--accent"),
        ("uPlot.min.css", "text/css", ".uplot"),
    ]:
        assert f"/static/{name}" in page
        response = await served.client.get(f"/static/{name}")
        assert response.status_code == 200, name
        assert response.headers["content-type"].startswith(media_type)
        assert has in response.text
    for missing in ("report.js", "app.py", "..%2Fapp.py", "index.html"):
        assert (await served.client.get(f"/static/{missing}")).status_code == 404


@pytest.mark.asyncio
async def test_commands(served: Served) -> None:
    client = served.client
    response = await client.post("/api/commands/play")
    assert (response.status_code, response.json()) == (200, {"result": None})
    assert (await client.get("/api/properties")).json()["state"] == "playing"
    assert (await client.post("/api/commands/pause", content=b"")).status_code == 200
    assert served.player.get("state") == "paused"
    # paused, an EOS would block the prerolled sinks and freeze the loop on the next stop
    assert (await client.post("/api/commands/eos")).status_code == 409

    bad = await client.post("/api/commands/seek", json={"position": -1})
    assert bad.status_code == 422
    assert bad.json()["errors"][0]["loc"] == ["position"]
    assert (await client.post("/api/commands/seek", json={})).status_code == 422
    assert (await client.post("/api/commands/seek", content=b"{")).status_code == 422
    assert (await client.post("/api/commands/seek", json=[1])).status_code == 422
    unknown = await client.post("/api/commands/nope")  # as the WebSocket says it
    assert (unknown.status_code, unknown.json()) == (
        404,
        {"detail": "Unknown command 'nope'", "code": "unknown_name", "hint": None},
    )
    await client.post("/api/commands/stop")
    assert served.player.get("state") == "null"


@pytest.mark.asyncio
async def test_a_command_that_cannot_run_is_refused_and_published(Gst: Any) -> None:
    player = Recorder.from_description(Recorder.description)
    async with player, serve(player, "127.0.0.1", 0) as listening:
        async with httpx.AsyncClient(base_url=listening.url) as client:
            model = (await client.get("/api/model")).json()
            assert model["unavailable"]["stop_recording"] == "Not recording"
            refused = await client.post("/api/commands/stop_recording")
            assert (refused.status_code, refused.json()) == (
                409,
                {"detail": "Not recording", "code": "command_failed", "hint": None},
            )
            ws_url = f"ws://127.0.0.1:{listening.port}/api/events"
            async with websockets.connect(ws_url) as ws:
                first = await snapshot(ws)
                assert first["model"]["unavailable"] == model["unavailable"]
                assert (await client.post("/api/commands/start_recording")).status_code == 200
                seen = await until(ws, lambda m: m["type"] == "commands")
                assert "stop_recording" not in seen[-1]["unavailable"]
                assert seen[-1]["unavailable"] == player.unavailable()


@pytest.mark.asyncio
async def test_commands_of_a_late_element(served: Served, Gst: Any) -> None:
    """A command that came after the app was made has no route of its own: it was 404."""
    await served.client.post("/api/commands/play")
    served.player.pipeline.add(Gst.ElementFactory.make("appsrc", "late"))
    for _ in range(50):
        if "late.end-of-stream" in served.player.describe().commands:
            break
        await asyncio.sleep(0.1)
    response = await served.client.post("/api/commands/late.end-of-stream")
    assert (response.status_code, response.json()) == (200, {"result": "ok"})


@pytest.mark.asyncio
@pytest.mark.parametrize("served", ["fakesrc ! decodebin name=d"], indirect=True)
async def test_an_element_that_is_not_exposed_is_exposed_with_the_command(
    served: Served, Gst: Any
) -> None:
    served.player.pipeline.get_by_name("d").add(Gst.ElementFactory.make("identity", "inner"))
    refused = await served.client.get("/api/elements/inner")
    assert (refused.status_code, refused.json()) == (
        404,
        {
            "detail": "'inner' is not exposed",
            "code": "unknown_name",
            "hint": 'expose it: POST /api/commands/expose {"element": "inner"}',
        },
    )
    exposed = await served.client.post("/api/commands/expose", json={"element": "inner"})
    assert (exposed.status_code, exposed.json()) == (200, {"result": None})
    assert (await served.client.get("/api/elements/inner")).json()["sleep-time"] == 0


@pytest.mark.asyncio
async def test_elements_and_properties(served: Served) -> None:
    client = served.client
    assert (await client.get("/api/elements/src")).json()["pattern"] == "smpte"
    response = await client.patch("/api/elements/src", json={"pattern": "ball"})
    assert (response.status_code, response.json()) == (200, {"pattern": "ball"})
    assert (await client.get("/api/elements/src")).json()["pattern"] == "ball"

    for element, body, status in [
        ("sink", {"last-message": "x"}, 422),
        ("sink", {"nope": 1}, 404),
        ("src", {"pattern": 99}, 422),
    ]:
        assert (await client.patch(f"/api/elements/{element}", json=body)).status_code == status
    assert (await client.get("/api/elements/nope")).status_code == 404
    assert (await client.patch("/api/elements/nope", json={})).status_code == 404

    # in order, stopping at the first error: what came before stays set
    response = await client.patch("/api/elements/src", json={"pattern": "snow", "is-live": "maybe"})
    assert response.status_code == 422 and response.json()["errors"]
    assert served.player.get("src.pattern") == "snow"

    properties = (await client.get("/api/properties")).json()
    assert set(properties) == {"state", "position", "duration", "ended"}
    assert (await client.patch("/api/properties", json={"state": "playing"})).status_code == 422
    assert (await client.patch("/api/properties", json={"src.pattern": "ball"})).status_code == 404


@pytest.mark.asyncio
async def test_an_error_has_a_code_and_a_hint(served: Served) -> None:
    client = served.client
    unknown = await client.patch("/api/elements/src", json={"patern": "ball"})
    assert (unknown.status_code, unknown.json()) == (
        404,
        {
            "detail": "Unknown property 'patern' of element 'src'",
            "code": "unknown_name",
            "hint": "did you mean 'pattern'?",
        },
    )
    invalid = (await client.patch("/api/elements/src", json={"pattern": 99})).json()
    assert invalid["code"] == "invalid_value" and invalid["errors"]


@pytest.mark.asyncio
async def test_the_schema_of_the_websocket(served: Served) -> None:
    response = await served.client.get("/api/schema/ws")
    assert response.status_code == 200
    assert response.json() == ws_schema()


@pytest.mark.asyncio
async def test_dotted_element_keys(Gst: Any) -> None:
    player = Player.from_description(COLLIDING)
    async with player, serve(player, "127.0.0.1", 0) as listening:
        async with httpx.AsyncClient(base_url=listening.url) as client:
            response = await client.patch("/api/elements/a.q", json={"max-size-buffers": 7})
            assert response.json() == {"max-size-buffers": 7}
            assert (await client.get("/api/elements/b.q")).json()["max-size-buffers"] == 200


@pytest.mark.asyncio
@pytest.mark.parametrize("served", [SLOW], ids=["slow"], indirect=True)
async def test_websocket(served: Served) -> None:
    async with websockets.connect(served.ws_url) as ws:
        first = await snapshot(ws)
        assert first["model"] == served.player.describe().model_dump(mode="json")
        assert first["values"]["state"] == "null" and first["values"]["src.pattern"] == "smpte"
        assert "sink.last-message" in first["values"]
        assert first["graph"] == served.player.graph().model_dump(mode="json")

        await ws.send(json.dumps({"id": 1, "set": {"src.pattern": "ball"}}))
        seen = await until(ws, lambda m: m["type"] == "reply")
        assert seen[-1] == {"type": "reply", "id": 1, "result": {"src.pattern": "ball"}}
        if not any(m["type"] == "property" for m in seen):  # the notify may come after the reply
            seen += await until(ws, lambda m: m["type"] == "property")
        event = next(m for m in seen if m["type"] == "property")
        assert event == {
            "type": "property",
            "path": "src.pattern",
            "element": "src",
            "property": "pattern",
            "value": "ball",
        }

        # a command is a task: the events stream while `play` waits for its state change
        await ws.send(json.dumps({"id": "p", "command": "play"}))
        seen = await until(ws, lambda m: m["type"] == "reply")
        states = [m for m in seen if m["type"] == "state"]
        assert states and states[0]["old"] == "null" and "pending" in states[0]
        assert seen[-1] == {"type": "reply", "id": "p", "result": None}
        seen = await until(ws, lambda m: m["type"] == "position" and m["position"] is not None)
        assert seen[-1]["position"] >= 0

        replies: list[tuple[dict[str, Any], int]] = [
            ({"id": 2, "command": "nope"}, 404),
            ({"id": 3, "command": "seek", "args": {"position": -1}}, 422),
            ({"id": 4, "set": {"src.nope": 1}}, 404),
            ({"id": 5, "set": {"state": "null"}}, 422),
            ({"id": 6, "set": [1]}, 422),
            ({"id": 7}, 422),
        ]
        for request, status in replies:
            await ws.send(json.dumps(request))
            reply = (await until(ws, lambda m: m["type"] == "reply"))[-1]
            assert (reply["id"], reply["error"]["status"]) == (request["id"], status)
            assert ("errors" in reply["error"]) == (request["id"] in (3, 6, 7))
            if request["id"] == 7:  # a bad message says what is wrong
                detail = 'Invalid message: Must be an object with "command" or "set"'
                assert reply["error"]["detail"] == detail
        await ws.send("not json")
        reply = (await until(ws, lambda m: m["type"] == "reply"))[-1]
        assert reply["id"] is None and reply["error"]["status"] == 422

        # the socket survived all of that
        await ws.send(json.dumps({"id": 8, "command": "pause"}))
        assert (await until(ws, lambda m: m["type"] == "reply"))[-1]["result"] is None


@pytest.mark.asyncio
async def test_two_websockets_both_get_a_property_change(served: Served) -> None:
    async with (
        websockets.connect(served.ws_url) as first,
        websockets.connect(served.ws_url) as second,
    ):
        await snapshot(first)
        await snapshot(second)
        await served.player.set("src.pattern", "ball")
        events = [
            (await until(ws, lambda m: m["type"] == "property"))[-1] for ws in (first, second)
        ]
        assert events[0] == events[1]
        assert events[0]["path"] == "src.pattern" and events[0]["value"] == "ball"


@pytest.mark.asyncio
async def test_the_history_over_rest_and_the_websocket(served: Served) -> None:
    client = served.client
    assert (await client.get("/api/history")).json() == {"changes": [], "position": 0}
    undo = await client.post("/api/commands/undo")
    assert (undo.status_code, undo.json()["detail"]) == (409, "Nothing to undo")
    async with websockets.connect(served.ws_url) as ws:
        assert (await snapshot(ws))["history"] == {"changes": [], "position": 0}
        await client.patch("/api/elements/q", json={"max-size-buffers": 7})
        change = {
            "kind": "set",
            "label": "set q.max-size-buffers",
            "origin": None,
            "path": "q.max-size-buffers",
            "old": 200,
            "new": 7,
        }
        history = {"changes": [change], "position": 1}
        assert (await client.get("/api/history")).json() == history
        assert (await until(ws, lambda m: m["type"] == "history"))[-1]["history"] == history

        undo = await client.post("/api/commands/undo")
        assert undo.json() == {"result": "set q.max-size-buffers"}
        assert served.player.get("q.max-size-buffers") == 200
        message = (await until(ws, lambda m: m["type"] == "history"))[-1]
        assert message["history"] == {"changes": [change], "position": 0}
    document = (await client.get("/openapi.json")).json()
    route = document["paths"]["/api/history"]["get"]
    assert {"200", "500"} <= set(route["responses"])
    assert "result" in str(document["paths"]["/api/commands/undo"]["post"]["responses"]["200"])


@pytest.mark.asyncio
async def test_an_insert_over_rest_is_in_the_history(served: Served) -> None:
    client = served.client
    await served.player.play()
    body = {"element": "identity name=id drop-probability=0.5", "after": "q"}
    response = await client.post("/api/commands/insert", json=body)
    assert response.json() == {"result": ["id"]}
    graph = (await client.get("/api/graph")).json()
    assert {(link["source"], link["sink"]) for link in graph["links"]} >= {
        ("q", "id"),
        ("id", "sink"),
    }
    (change,) = (await client.get("/api/history")).json()["changes"]
    assert change == {
        "kind": "insert",
        "label": "insert id after q",
        "origin": None,
        "bin": None,
        "upstream": {"element": "q", "pad": "src"},
        "downstream": {"element": "sink", "pad": "sink"},
        "elements": [
            {
                "factory": "identity",
                "name": "id",
                "properties": {"drop-probability": 0.5},
                "sink_pad": "sink",
                "src_pad": "src",
            }
        ],
    }
    again = await client.post("/api/commands/insert", json=body)
    assert again.status_code == 409
    assert again.json()["detail"] == "The pipeline has an element named 'id' already"


@pytest.mark.asyncio
async def test_an_element_added_later_comes_as_a_graph_and_a_model_with_its_values(
    served: Served, Gst: Any
) -> None:
    async with websockets.connect(served.ws_url) as ws:
        await snapshot(ws)
        served.player.pipeline.add(Gst.ElementFactory.make("identity", "late"))
        seen = await until(ws, lambda m: m["type"] == "model")
        graph = next(m["graph"] for m in seen if m["type"] == "graph")  # first, the same change
        assert "late" in graph["nodes"]
        assert "late" in seen[-1]["model"]["elements"]
        assert seen[-1]["values"]["late.sleep-time"] == 0
        assert not any(path.startswith("src.") for path in seen[-1]["values"])  # known already


@pytest.mark.asyncio
async def test_a_new_connection_gets_the_error_that_stopped_the_pipeline(Gst: Any) -> None:
    player = Player.from_description("filesrc name=src ! fakesink")
    async with player, serve(player, "127.0.0.1", 0) as listening:
        ws_url = f"ws://127.0.0.1:{listening.port}/api/events"
        with pytest.raises(MixTapeError):
            await player.play()  # no location: the pipeline stops with an error

        async with websockets.connect(ws_url) as ws:
            first, second = await snapshot(ws), await message(ws)
            assert first["values"]["state"] == "null"
            assert second["type"] == "error" and second["source"] == "src"
            assert player.error is not None and second["message"] == player.error.message

        await player.set("src.location", __file__)
        await player.play()  # started again: the error is over
        async with websockets.connect(ws_url) as ws:
            await snapshot(ws)
            try:  # the file ends at once: an EOS, no error
                while (m := json.loads(await asyncio.wait_for(ws.recv(), 0.3)))["type"] != "error":
                    pass
            except asyncio.TimeoutError:
                return
            pytest.fail(f"an error after a successful play: {m}")


@pytest.mark.asyncio
async def test_a_disconnect_cancels_the_pending_commands(served: Served) -> None:
    await served.player.play()
    async with websockets.connect(served.ws_url) as ws:
        await message(ws)
        await ws.send(json.dumps({"id": 1, "command": "eos", "args": {"timeout": 30}}))
        await asyncio.sleep(0.2)
    await asyncio.sleep(0.2)
    assert not served.player._machine._eos_waiters  # the cancelled command discarded its waiter


class Odd(Player):
    """Values JSON has no numbers for, a long one and a command that fails."""

    text = ""

    @prop
    def top(self) -> float:
        return math.nan

    @prop
    def stats(self) -> dict[str, list[float]]:
        return {"x": [math.inf, -math.inf]}

    @prop
    def long(self) -> str:
        return self.text

    @command
    def ratio(self) -> dict[str, float]:
        return {"x": math.nan}

    @command
    def broken(self) -> None:
        raise RuntimeError("a bug")


@pytest.mark.asyncio
async def test_nan_and_infinities_are_null_everywhere(Gst: Any) -> None:
    player = Odd.from_description("fakesink")
    nulls = {"top": None, "stats": {"x": [None, None]}}
    async with player, serve(player, "127.0.0.1", 0) as listening:
        async with httpx.AsyncClient(base_url=listening.url) as client:
            properties = (await client.get("/api/properties")).json()
            assert {path: properties[path] for path in nulls} == nulls
            response = await client.post("/api/commands/ratio")
            assert response.json() == {"result": {"x": None}}
        async with websockets.connect(f"ws://127.0.0.1:{listening.port}/api/events") as ws:
            values = (await snapshot(ws))["values"]  # an infinity once closed the socket here
            assert {path: values[path] for path in nulls} == nulls
            player.notify("stats")  # once logged and dropped
            seen = await until(ws, lambda m: m["type"] == "property")
            assert seen[-1]["value"] == nulls["stats"]
            await ws.send(json.dumps({"id": 1, "command": "ratio"}))  # once a 500
            assert (await until(ws, lambda m: m["type"] == "reply"))[-1]["result"] == {"x": None}


@pytest.mark.asyncio
async def test_an_unexpected_error_is_json(Gst: Any) -> None:
    player = Odd.from_description("fakesink")
    async with player, serve(player, "127.0.0.1", 0) as listening:
        async with httpx.AsyncClient(base_url=listening.url) as client:
            response = await client.post("/api/commands/broken")
    assert (response.status_code, response.json()) == (
        500,
        {"detail": "Internal error", "code": "internal", "hint": None},
    )


@pytest.mark.asyncio
async def test_a_burst_of_events_reaches_a_client_that_reads(Gst: Any) -> None:
    """More events in one go than the buffer holds: it once dropped the client."""
    player = Odd.from_description("fakesink")
    async with player, serve(player, "127.0.0.1", 0) as listening:
        async with websockets.connect(f"ws://127.0.0.1:{listening.port}/api/events") as ws:
            await snapshot(ws)
            for _ in range(ws_module.SEND_BUFFER * 2):
                player.notify("long")
            for _ in range(ws_module.SEND_BUFFER * 2):
                assert (await until(ws, lambda m: m["type"] == "property"))[-1]["path"] == "long"
            await ws.send(json.dumps({"id": 1, "command": "ratio"}))  # and it is still served
            assert (await until(ws, lambda m: m["type"] == "reply"))[-1]["id"] == 1


CLOSED_1013 = b"\x88\x02" + (1013).to_bytes(2)  # a close frame: 1013, try again later


async def raw_client(
    player: Player, port: int
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    """A WebSocket client with a small receive buffer, which reads only what a test reads."""
    sock = socket.socket()
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
    sock.setblocking(False)
    await asyncio.get_running_loop().sock_connect(sock, ("127.0.0.1", port))
    reader, writer = await asyncio.open_connection(sock=sock)
    writer.write(
        b"GET /api/events HTTP/1.1\r\nHost: 127.0.0.1\r\nUpgrade: websocket\r\n"
        b"Connection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
        b"Sec-WebSocket-Version: 13\r\n\r\n"
    )
    await reader.readuntil(b"\r\n\r\n")  # accepted: it gets its stream
    for _ in range(100):
        if player._events._streams:
            break
        await asyncio.sleep(0.01)
    assert player._events._streams
    return reader, writer


@pytest.mark.asyncio
async def test_a_client_that_reads_too_slowly_is_dropped(
    Gst: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Else what it has not read yet waits for it in memory, more and more."""
    monkeypatch.setattr(ws_module, "SEND_GRACE", 0.2)
    player = Odd.from_description("fakesink")
    player.text = "x" * 10_000
    async with player, serve(player, "127.0.0.1", 0) as listening:
        reader, writer = await raw_client(player, listening.port)
        streams = player._events._streams
        closed = CLOSED_1013

        async def read_slowly() -> bytes:  # about 400 kB/s
            received = b""
            while not received.endswith(closed):
                received += await reader.read(4096)
                await asyncio.sleep(0.01)
            return received

        reading = asyncio.create_task(read_slowly())
        for _ in range(2000):  # 10 kB every 2 ms, 5 MB/s
            player.notify("long")
            await asyncio.sleep(0.002)
            if not streams:
                break
        assert not streams  # the server gave up on it
        assert len(await asyncio.wait_for(reading, 10)) < 3_000_000
        writer.close()


@pytest.mark.asyncio
async def test_a_flood_drops_a_client_that_does_not_read(
    Gst: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Within its grace, and with no event after the flood: a stalled page held 300 MB."""
    monkeypatch.setattr(ws_module, "SEND_BYTES", 1_000_000)
    player = Odd.from_description("fakesink")
    player.text = "x" * 10_000
    async with player, serve(player, "127.0.0.1", 0) as listening:
        reader, writer = await raw_client(player, listening.port)
        streams = player._events._streams
        for _ in range(300):  # 3 MB in one go
            player.notify("long")
        for _ in range(100):
            if not streams:
                break
            await asyncio.sleep(0.01)
        assert not streams  # well before SEND_GRACE
        received = b""
        while not received.endswith(CLOSED_1013):
            received += await asyncio.wait_for(reader.read(65536), 5)
        writer.close()


class Point(BaseModel):
    x: int
    y: int = 0


class Draw(Player):
    @command
    def go(self, where: Point, path: list[Point]) -> Point:
        """Go there."""
        return where


@pytest.mark.asyncio
async def test_openapi_has_typed_bodies_and_no_defs(Gst: Any) -> None:
    player = Draw.from_description("fakesink")
    async with player, serve(player, "127.0.0.1", 0) as listening:
        async with httpx.AsyncClient(base_url=listening.url) as client:
            response = await client.get("/openapi.json")
            assert response.status_code == 200
            assert "#/$defs" not in response.text
            body = response.json()["paths"]["/api/commands/go"]["post"]["requestBody"]
            assert (
                body["content"]["application/json"]["schema"]["properties"]["where"]["properties"][
                    "x"
                ]["type"]
                == "integer"
            )
            ok = await client.post("/api/commands/go", json={"where": {"x": "2"}, "path": []})
            assert ok.json() == {"result": {"x": 2, "y": 0}}
            bad = await client.post("/api/commands/go", json={"where": {"x": "a"}, "path": []})
            assert bad.status_code == 422 and bad.json()["errors"][0]["loc"][:2] == ["where", "x"]


@pytest.mark.asyncio
async def test_openapi_says_the_version_and_documents_the_real_errors(Gst: Any) -> None:
    player = Draw.from_description("fakesink")
    async with player, serve(player, "127.0.0.1", 0) as listening:
        async with httpx.AsyncClient(base_url=listening.url) as client:
            document = (await client.get("/openapi.json")).json()
            assert document["info"]["version"] == importlib.metadata.version("mixtape")
            assert "HTTPValidationError" not in document["components"]["schemas"]
            assert "ValidationError" not in document["components"]["schemas"]
            schema = document["components"]["schemas"]["ErrorBody"]
            responses = {
                (path, status): response
                for path, methods in document["paths"].items()
                for operation in methods.values()
                for status, response in operation["responses"].items()
                if status != "200"
            }
            for response in responses.values():  # one schema for every error of every route
                ref = response["content"]["application/json"]["schema"]["$ref"]
                assert ref == "#/components/schemas/ErrorBody"
            assert {s for _, s in responses} == {"403", "404", "409", "422", "500"}
            for sent in (
                await client.post("/api/commands/go", json={"where": {"x": "a"}, "path": []}),
                await client.get("/api/elements/nope"),
                await client.get("/api/elements/nope", headers={"Host": "evil.example"}),
            ):
                assert sent.status_code in (404, 422, 403)
                assert set(schema["required"]) <= set(sent.json()) <= set(schema["properties"])


@pytest.mark.asyncio
async def test_a_feature_in_the_model_commands_and_events(Gst: Any) -> None:
    player = Player.from_description(PIPELINE, features=[Feat(step=2)])
    async with player, serve(player, "127.0.0.1", 0) as listening:
        async with httpx.AsyncClient(base_url=listening.url) as client:
            model = (await client.get("/api/model")).json()
            assert model["features"] == ["feat"]
            assert model["properties"]["feat.level"]["builtin"] is False
            assert "feat.bump" in model["commands"]
            assert (await client.get("/api/properties")).json()["feat.level"] == 0
            bad = await client.patch("/api/properties", json={"feat.level": 1})
            assert bad.status_code == 422
            ws_url = f"ws://127.0.0.1:{listening.port}/api/events"
            async with websockets.connect(ws_url) as ws:
                assert (await snapshot(ws))["values"]["feat.level"] == 0
                response = await client.post("/api/commands/feat.bump", json={"times": 2})
                assert (response.status_code, response.json()) == (200, {"result": 4})
                seen = await until(ws, lambda m: m["type"] == "property")
                assert seen[-1] == {
                    "type": "property",
                    "path": "feat.level",
                    "element": None,
                    "property": None,
                    "value": 4,
                }
            assert (await client.post("/api/commands/feat.nope")).status_code == 404


@pytest.mark.asyncio
async def test_an_origin_that_is_not_the_host_is_refused(served: Served) -> None:
    host = served.url.removeprefix("http://")
    same = await served.client.get("/api/model", headers={"Origin": f"http://{host}"})
    assert same.status_code == 200  # a page of the server itself
    other = await served.client.get("/api/model", headers={"Origin": "http://evil.example"})
    assert other.status_code == 403
    assert (await served.client.get("/api/model", headers={"Origin": "null"})).status_code == 403

    with pytest.raises(InvalidStatus) as refused:
        async with websockets.connect(served.ws_url, origin=Origin("http://evil.example")):
            pass
    assert refused.value.response.status_code == 403
    async with websockets.connect(served.ws_url, origin=Origin(f"http://{host}")) as ws:
        await snapshot(ws)


@pytest.mark.parametrize(
    ("host", "loopback", "allowed"),
    [
        ("127.0.0.1:8080", True, True),
        ("127.0.0.2:8080", True, True),
        ("[::1]:8080", True, True),
        ("localhost:8080", True, True),
        ("192.168.1.5:8080", True, False),
        ("evil.example:8080", True, False),
        ("192.168.1.5:8080", False, True),
        ("localhost:8080", False, True),
        ("evil.example:8080", False, False),  # rebound to the LAN address
    ],
)
def test_the_host_must_name_this_machine(host: str, loopback: bool, allowed: bool) -> None:
    headers = {"host": host, "origin": f"http://{host}"}
    assert (check_headers(headers, loopback=loopback) is None) == allowed


@pytest.mark.parametrize("loopback", [True, False])
@pytest.mark.parametrize(
    ("host", "origin", "allowed"),
    [
        ("box.example", None, True),
        ("BOX.Example:8080", None, True),  # case does not matter, and a port is not the name
        ("box.example", "https://box.example", True),  # a browser behind a proxy
        ("box.example:8443", "https://box.example:8443", True),
        ("box.example", "https://box.example:8443", False),  # the proxy dropped the port
        ("box.example", "https://evil.example", False),
        ("www.box.example", None, False),  # exact, no wildcards
        ("evil.example", None, False),
    ],
)
def test_an_allowed_host_is_accepted_on_any_bind(
    host: str, origin: str | None, allowed: bool, loopback: bool
) -> None:
    headers = {"host": host} | ({"origin": origin} if origin else {})
    allowed_hosts = allowed_host_names(["box.EXAMPLE"])
    refused = check_headers(headers, loopback=loopback, allowed_hosts=allowed_hosts)
    assert (refused is None) == allowed
    if host.startswith("evil"):
        assert check_headers(headers, loopback=loopback) is not None  # and not without it


def test_allowed_hosts_is_a_collection_of_names_not_a_str(Gst: Any) -> None:
    player = Player.from_description(PIPELINE)
    with pytest.raises(TypeError, match="not one str"):
        create_app(player, allowed_hosts="box.example")
    with pytest.raises(ValueError, match="without scheme, port or path"):
        create_app(player, allowed_hosts=["https://box.example"])
    assert allowed_host_names(["Box.Example", "::1"]) == {"box.example", "::1"}


@pytest.mark.asyncio
async def test_serve_accepts_the_hosts_it_is_given(Gst: Any) -> None:
    player = Player.from_description(PIPELINE)
    async with player, serve(player, "127.0.0.1", 0, allowed_hosts=["Box.example"]) as listening:
        async with httpx.AsyncClient(base_url=listening.url) as client:
            for host, status in (("box.example", 200), ("other.example", 403)):
                response = await client.get("/api/model", headers={"Host": host})
                assert response.status_code == status
            for name, accepted in (("box.example", True), ("other.example", False)):
                sock = socket.create_connection(("127.0.0.1", listening.port))
                try:
                    async with websockets.connect(
                        f"ws://{name}:{listening.port}/api/events", sock=sock
                    ) as ws:
                        await snapshot(ws)
                except InvalidStatus as refused:
                    assert not accepted and refused.response.status_code == 403
                else:
                    assert accepted


def run_python(code: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)


def test_core_imports_without_the_http_extra() -> None:
    code = (
        "import sys; sys.modules['fastapi'] = None; sys.modules['uvicorn'] = None; "
        "import mixtape, mixtape.cli, mixtape.player"
    )
    result = run_python(code)
    assert result.returncode == 0, result.stderr


def test_cli_serves_after_eos_and_stops_on_sigint() -> None:
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "mixtape",
            "-v",
            "run",
            "--http",
            "127.0.0.1:0",
            "videotestsrc num-buffers=10 ! fakesink",
        ],
        stderr=subprocess.PIPE,
        text=True,
    )
    stderr = process.stderr
    assert stderr is not None
    lines: queue.Queue[str] = queue.Queue()

    def read() -> None:
        for line in stderr:
            lines.put(line)

    threading.Thread(target=read, daemon=True).start()

    def wait_for(text: str) -> str:
        deadline = time.monotonic() + 10
        while True:
            line = lines.get(timeout=max(deadline - time.monotonic(), 0.01))
            if text in line:
                return line

    try:
        url = wait_for("Serving on ").split("Serving on ")[1].strip()
        assert not url.endswith(":0")  # the port it got
        wait_for("EOS")
        time.sleep(0.2)
        assert process.poll() is None  # an EOS does not end it
        with urllib.request.urlopen(f"{url}/api/model", timeout=5) as response:
            assert json.load(response)["name"] == "Player"
        process.send_signal(signal.SIGINT)
        assert process.wait(timeout=5) == 0
    finally:
        process.kill()
        process.wait()


def test_cli_allow_host_reaches_the_server() -> None:
    argv = [sys.executable, "-m", "mixtape", "run", "--http", "0", "--json", "--timeout", "10"]
    process = subprocess.Popen(
        [*argv, "--allow-host", "box.example", "fakesink"], stdout=subprocess.PIPE, text=True
    )
    assert process.stdout is not None
    try:
        url = json.loads(process.stdout.readline())["url"]
        status = {}
        for host in ("box.example", "other.example"):
            request = urllib.request.Request(f"{url}/api/model", headers={"Host": host})
            try:
                status[host] = urllib.request.urlopen(request, timeout=5).status
            except urllib.error.HTTPError as exc:
                status[host] = exc.code
        assert status == {"box.example": 200, "other.example": 403}
        process.send_signal(signal.SIGINT)
        assert process.wait(timeout=5) == 0
    finally:
        process.kill()
        process.wait()


def test_cli_json_prints_the_url_once_listening() -> None:
    argv = [sys.executable, "-m", "mixtape", "run", "--http", "0", "--json", "--timeout", "10"]
    process = subprocess.Popen(
        [*argv, "videotestsrc is-live=true ! fakesink"], stdout=subprocess.PIPE, text=True
    )
    assert process.stdout is not None
    try:
        url = json.loads(process.stdout.readline())["url"]
        with urllib.request.urlopen(f"{url}/api/model", timeout=5) as response:
            assert response.status == 200
        process.send_signal(signal.SIGINT)
        assert process.wait(timeout=5) == 0
    finally:
        process.kill()
        process.wait()
