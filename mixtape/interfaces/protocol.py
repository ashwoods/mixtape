"""The messages of the `/api/events` WebSocket, as pydantic models: one per message, and a union
for each direction. They are the one source of the protocol: the server builds and validates its
messages with them, checks a client's with them, and `ws_schema()` makes its JSON Schema from
them, which `mixtape schema ws` prints and `GET /api/schema/ws` returns.

The server sends `ServerMessage`s, one JSON object per message, told apart by `type`: first a
`model`, the `values`, the `graph` and the `history`, and the `error` that stopped the pipeline
if one did, then one message per event, and a `reply` to each message of the client.
`mixtape run --events jsonl` prints the same messages but the replies, one per line.

The client sends `ClientMessage`s: a `CommandRequest` or a `SetRequest`, told apart by their
`command` or `set`. A field of a message that has a default is sent only when it was given.
NaN and infinities are sent as null. This needs neither GStreamer nor the http extra."""

import copy
import functools
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Discriminator,
    Field,
    SerializerFunctionWrapHandler,
    Tag,
    TypeAdapter,
    model_serializer,
)
from pydantic.json_schema import SkipJsonSchema

from ..spec import GraphSpec, HistorySpec, PlayerSpec

State = Literal["void-pending", "null", "ready", "paused", "playing"]
"""A state of the pipeline, as GStreamer's nick names it"""


def _type_required(schema: dict[str, Any]) -> None:
    """A message's `type` has a default, to build it without, but is always sent."""
    if "type" in schema["properties"]:
        schema["required"] = ["type", *schema.get("required", [])]


class _Message(BaseModel):
    """A message: its fields with a default are sent only when they were given, as `values` of a
    `model` message, `result` or `error` of a reply."""

    model_config = ConfigDict(use_attribute_docstrings=True, json_schema_extra=_type_required)

    @model_serializer(mode="wrap")
    def _given(self, handler: SerializerFunctionWrapHandler) -> Any:
        data = handler(self)
        return {k: v for k, v in data.items() if k == "type" or k in self.model_fields_set}


class ModelMessage(_Message):
    """The model, as `GET /api/model`: first on a connection, then whenever the exposed elements
    change, with the `values` of the elements it adds."""

    type: Literal["model"] = "model"
    model: PlayerSpec
    values: dict[str, Any] = {}
    """`{path: value}` of the readable properties of the elements the model adds; not in the
    first `model` message, whose values come in the `values` message after it"""


class ValuesMessage(_Message):
    """Every readable property, second on a connection."""

    type: Literal["values"] = "values"
    values: dict[str, Any]
    """`{path: value}`"""


class GraphMessage(_Message):
    """The graph, as `GET /api/graph`: third on a connection, then whenever the pipeline's shape
    changes."""

    type: Literal["graph"] = "graph"
    graph: GraphSpec


class HistoryMessage(_Message):
    """The history of changes, as `GET /api/history`: fourth on a connection, then whenever it
    changes: a change, an undo, a redo."""

    type: Literal["history"] = "history"
    history: HistorySpec


class StateMessage(_Message):
    """The pipeline changed state."""

    type: Literal["state"] = "state"
    old: State
    new: State
    pending: State
    """The state it is still going to, `void-pending` for none"""


class PropertyMessage(_Message):
    """A property changed, from anywhere."""

    type: Literal["property"] = "property"
    path: str
    """The property's path, as `GET /api/model` lists it"""
    element: str | None
    """The element, null for a property of the player (`ended`)"""
    property: str | None
    """The element's property, null for a property of the player"""
    value: Any
    """The new value, as `GET /api/properties` or `GET /api/elements/<element>` reads it"""


class EosMessage(_Message):
    """The stream ended, just after the `property` message that sets `ended` to true."""

    type: Literal["eos"] = "eos"


class ErrorMessage(_Message):
    """An error on the bus; a new connection also gets the error that stopped the pipeline."""

    type: Literal["error"] = "error"
    source: str
    """The element that posted it"""
    message: str
    debug: str | None


class WarningMessage(_Message):
    """A warning on the bus."""

    type: Literal["warning"] = "warning"
    source: str
    """The element that posted it"""
    message: str
    debug: str | None


class PositionMessage(_Message):
    """The position or the duration changed: once on connecting, then read four times a
    second."""

    type: Literal["position"] = "position"
    position: float | None
    """Seconds, null when unknown"""
    duration: float | None
    """Seconds, null when unknown"""


class CommandsMessage(_Message):
    """The commands that cannot run changed."""

    type: Literal["commands"] = "commands"
    unavailable: dict[str, str]
    """`{name: reason}` of each command that cannot run now"""


class ReplyError(_Message):
    """Why a client's message failed: the body of the REST API's error, with its status."""

    status: int
    """The HTTP status REST answers with: 404, 409, 422 or 500"""
    detail: str
    """What went wrong"""
    errors: list[dict[str, Any]] = []
    """For an invalid value only: what is wrong with each, as pydantic reports it"""
    code: str
    """The stable name of the error, as the command line's `--json` errors give it"""
    hint: str | None
    """The close names of an unknown name (`did you mean`), else null"""


class ReplyMessage(_Message):
    """The answer to a message of the client, once it is done, with its `result` or its
    `error`. A command that takes time does not hold up the events."""

    type: Literal["reply"] = "reply"
    id: Any
    """The `id` of the client's message, null when it had none or was not an object"""
    result: Any = None
    """What the command returned, or the values as they read back after a set"""
    error: ReplyError | SkipJsonSchema[None] = None


ServerMessage = Annotated[
    ModelMessage
    | ValuesMessage
    | GraphMessage
    | HistoryMessage
    | StateMessage
    | PropertyMessage
    | EosMessage
    | ErrorMessage
    | WarningMessage
    | PositionMessage
    | CommandsMessage
    | ReplyMessage,
    Field(discriminator="type"),
]
"""A message of the server, by its `type`"""


class CommandRequest(BaseModel):
    """Run a command: `{"id": 1, "command": "play", "args": {}}`."""

    model_config = ConfigDict(use_attribute_docstrings=True)

    id: Any = None
    """Any value, sent back in the reply"""
    command: str
    """The command's name, as `GET /api/model` lists it"""
    args: dict[str, Any] | None = None
    """Its arguments by name"""


class SetRequest(BaseModel):
    """Set properties, in order, up to the first that fails: `{"id": 2, "set": {"vol.volume":
    0.5}}`. The reply's result is the values as they read back. A message with a `command` is
    a command, set or not."""

    model_config = ConfigDict(
        use_attribute_docstrings=True, json_schema_extra={"not": {"required": ["command"]}}
    )

    id: Any = None
    """Any value, sent back in the reply"""
    set: dict[str, Any]
    """`{path: value}`"""


def _request_kind(message: Any) -> str | None:
    fields = vars(message) if isinstance(message, BaseModel) else message
    if not isinstance(fields, dict):
        return None
    return "command" if "command" in fields else "set" if "set" in fields else None


ClientMessage = Annotated[
    Annotated[CommandRequest, Tag("command")] | Annotated[SetRequest, Tag("set")],
    Discriminator(
        _request_kind,
        custom_error_type="invalid_message",
        custom_error_message='Must be an object with "command" or "set"',
    ),
]
"""A message of the client: a command if it has `command`, else a set if it has `set`"""

CLIENT_MESSAGE: TypeAdapter[CommandRequest | SetRequest] = TypeAdapter(ClientMessage)
SERVER_MESSAGE: TypeAdapter[Any] = TypeAdapter(ServerMessage)


def ws_schema() -> dict[str, Any]:
    """The JSON Schema of the messages of `/api/events`: `ServerMessage` and `ClientMessage` in
    its `$defs`, and a message of either at its top."""
    return copy.deepcopy(_ws_schema())


@functools.cache
def _ws_schema() -> dict[str, Any]:
    """`ws_schema()`, made once.

    Both are validation schemas: the serializer of `_Message` only leaves out what was not
    given, and the models have no serializers of their own."""
    found, schema = TypeAdapter.json_schemas(
        [("server", "validation", SERVER_MESSAGE), ("client", "validation", CLIENT_MESSAGE)]
    )
    defs = schema["$defs"]
    defs["ServerMessage"] = found["server", "validation"]
    defs["ClientMessage"] = found["client", "validation"]
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "The messages of mixtape's /api/events WebSocket",
        "description": "The server sends ServerMessage, told apart by `type`; the client sends "
        "ClientMessage, a command or a set. A field with a default is sent only when it was "
        "given. NaN and infinities are sent as null.",
        "anyOf": [{"$ref": "#/$defs/ServerMessage"}, {"$ref": "#/$defs/ClientMessage"}],
        "$defs": dict(sorted(defs.items())),
    }
