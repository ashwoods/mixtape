"""The models of the `/api/events` messages: the JSON they send is the JSON of the dicts the
server sent before them, byte for byte, and the schema the docs publish is theirs."""

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from mixtape import Player, events
from mixtape.cli import main
from mixtape.exceptions import (
    CommandError,
    InvalidValueError,
    PlayerPipelineError,
    UnknownNameError,
)
from mixtape.interfaces.encoding import encode_json
from mixtape.interfaces.http.errors import INTERNAL_ERROR, describe_error
from mixtape.interfaces.http.ws import _error, _request
from mixtape.interfaces.messages import EventEncoder, _element_values, encode_event
from mixtape.interfaces.protocol import (
    CLIENT_MESSAGE,
    SERVER_MESSAGE,
    CommandRequest,
    ReplyMessage,
    SetRequest,
    _Message,
    ws_schema,
)

HTTP_DOCS = Path(__file__).resolve().parent.parent / "docs" / "http.md"


def same(new: Any, old: dict[str, Any]) -> None:
    """`new` is sent as `old` was, byte for byte, and reads back as itself."""
    assert encode_json(new) == encode_json(old)
    assert SERVER_MESSAGE.validate_json(encode_json(new)) == new


def test_events_are_sent_as_before(Gst: Any) -> None:
    error = PlayerPipelineError("src", "Internal data stream error.", "streaming stopped")
    cases: list[tuple[events.Event, dict[str, Any]]] = [
        (
            events.StateChanged(Gst.State.READY, Gst.State.PAUSED, Gst.State.VOID_PENDING),
            {"type": "state", "old": "ready", "new": "paused", "pending": "void-pending"},
        ),
        (
            events.PropertyChanged("vol.volume", "vol", "volume", 0.5),
            {
                "type": "property",
                "path": "vol.volume",
                "element": "vol",
                "property": "volume",
                "value": 0.5,
            },
        ),
        (
            events.PropertyChanged("ended", None, None, True),
            {"type": "property", "path": "ended", "element": None, "property": None, "value": True},
        ),
        (events.Eos(), {"type": "eos"}),
        (
            events.ElementError(error),
            {
                "type": "error",
                "source": "src",
                "message": "Internal data stream error.",
                "debug": "streaming stopped",
            },
        ),
        (
            events.ElementWarning("sink", "Slow", None),
            {"type": "warning", "source": "sink", "message": "Slow", "debug": None},
        ),
        (
            events.Position(1.5, None),
            {"type": "position", "position": 1.5, "duration": None},
        ),
        (
            events.CommandsChanged({"finish": "Not recording"}),
            {"type": "commands", "unavailable": {"finish": "Not recording"}},
        ),
    ]
    for event, old in cases:
        same(encode_event(event), old)
    # NaN and infinities as null, as before
    nan = encode_event(events.PropertyChanged("x", None, None, float("nan")))
    old = {"type": "property", "path": "x", "element": None, "property": None, "value": None}
    assert encode_json(nan) == encode_json(old)
    # a value JSON cannot carry is a ValueError, which the socket and the jsonl printer skip
    with pytest.raises(ValueError):
        encode_json(ReplyMessage(id=1, result={"a": object()}))


@pytest.mark.asyncio
async def test_the_snapshot_and_shape_changes_are_sent_as_before(Gst: Any) -> None:
    async with Player.from_description("audiotestsrc ! volume name=vol ! fakesink") as player:
        await player.set("vol.volume", 0.5)  # a change in the history
        model, graph, history = player.describe(), player.graph(), player.history
        assert history.changes
        dumped = {
            "model": model.model_dump(mode="json"),
            "graph": graph.model_dump(mode="json"),
            "history": history.model_dump(mode="json"),
        }
        first = EventEncoder(player).snapshot()
        assert [m.type for m in first] == ["model", "values", "graph", "history"]
        same(first[0], {"type": "model", "model": dumped["model"]})
        values = json.loads(encode_json(first[1]))["values"]
        assert values["vol.volume"] == 0.5
        same(first[1], {"type": "values", "values": values})
        same(first[2], {"type": "graph", "graph": dumped["graph"]})
        same(first[3], {"type": "history", "history": dumped["history"]})
        same(encode_event(events.GraphChanged(graph)), {"type": "graph", "graph": dumped["graph"]})
        same(
            encode_event(events.HistoryChanged(history)),
            {"type": "history", "history": dumped["history"]},
        )
        # a model that adds elements comes with their values; one that adds none with none
        added = _element_values(player, model, set(model.elements))
        assert added["vol.volume"] == 0.5
        new = EventEncoder(player).encode(events.ModelChanged(model))
        same(new, {"type": "model", "model": dumped["model"], "values": added})
        encoder = EventEncoder(player)
        encoder.snapshot()
        again = encoder.encode(events.ModelChanged(model))
        same(again, {"type": "model", "model": dumped["model"], "values": {}})


@pytest.mark.parametrize(
    "exc",
    [
        UnknownNameError("Unknown command 'pausee'", hint="did you mean 'pause'?"),
        InvalidValueError("Invalid arguments", [{"type": "x", "loc": ["position"], "input": -1}]),
        CommandError("Not recording"),
        RuntimeError("a bug"),
    ],
    ids=lambda e: type(e).__name__,
)
def test_replies_are_sent_as_before(exc: Exception) -> None:
    same(
        ReplyMessage(id=1, result={"vol.volume": 0.5}),
        {"type": "reply", "id": 1, "result": {"vol.volume": 0.5}},
    )
    same(ReplyMessage(id="p", result=None), {"type": "reply", "id": "p", "result": None})
    if isinstance(exc, (UnknownNameError, InvalidValueError, CommandError)):
        status, body = describe_error(exc)
    else:
        status, body = 500, INTERNAL_ERROR
    old = {"type": "reply", "id": None, "error": {"status": status, **body}}
    same(ReplyMessage(id=None, error=_error(exc)), old)


@pytest.mark.parametrize(
    ("message", "detail", "errors"),
    [
        ({"id": 7}, 'Invalid message: Must be an object with "command" or "set"', [()]),
        ([1], 'Invalid message: Must be an object with "command" or "set"', [()]),
        (
            {"command": 3},
            "Invalid message: command: Input should be a valid string",
            [("command",)],
        ),
        (
            {"command": "seek", "args": [1]},
            "Invalid message: args: Input should be a valid dictionary",
            [("args",)],
        ),
        ({"set": [1]}, "Invalid message: set: Input should be a valid dictionary", [("set",)]),
    ],
)
def test_a_bad_client_message_is_named(message: Any, detail: str, errors: list[tuple[str]]) -> None:
    with pytest.raises(InvalidValueError) as raised:
        _request(message)
    assert str(raised.value) == detail
    assert [e["loc"] for e in raised.value.errors] == errors


def test_client_messages() -> None:
    assert _request({"id": 1, "command": "play"}) == CommandRequest(id=1, command="play")
    assert _request({"set": {"vol.volume": 0.5}, "other": 1}) == SetRequest(set={"vol.volume": 0.5})
    # a message with both is a command, as before
    assert isinstance(CLIENT_MESSAGE.validate_python({"command": "x", "set": {}}), CommandRequest)


def test_the_schema_has_every_message_and_the_docs_too(capsys: pytest.CaptureFixture[str]) -> None:
    messages = {
        m.model_fields["type"].default: m
        for m in _Message.__subclasses__()
        if "type" in m.model_fields
    }
    assert main(["schema", "ws"]) == 0
    schema = json.loads(capsys.readouterr().out)
    assert schema == ws_schema()
    mapping = schema["$defs"]["ServerMessage"]["discriminator"]["mapping"]
    assert mapping == {kind: f"#/$defs/{m.__name__}" for kind, m in messages.items()}
    models: list[type[BaseModel]] = [*messages.values(), CommandRequest, SetRequest]
    for model in models:
        assert schema["$defs"][model.__name__]["description"]  # its docstring
    # a message with both is a command for the schema too: one of the two, not both
    assert schema["$defs"]["SetRequest"]["not"] == {"required": ["command"]}
    assert [r["$ref"] for r in schema["$defs"]["ClientMessage"]["oneOf"]] == [
        "#/$defs/CommandRequest",
        "#/$defs/SetRequest",
    ]
    # the page that describes them names each
    page = HTTP_DOCS.read_text()
    assert not [kind for kind in messages if f"`{kind}`" not in page]
