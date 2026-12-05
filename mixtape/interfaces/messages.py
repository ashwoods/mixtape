"""The messages of a player's events, which the `/api/events` WebSocket sends and
`mixtape run --events jsonl` prints: a snapshot of the model, the values, the graph and the
history, then one message per event. Their models are in `interfaces.protocol`. This needs no
http extra. The messages become JSON text with `encoding.encode_json`."""

from typing import Any

from .. import events
from ..exceptions import UnknownNameError
from ..spec import PlayerSpec
from ..player import Player
from .protocol import (
    CommandsMessage,
    EosMessage,
    ErrorMessage,
    GraphMessage,
    HistoryMessage,
    ModelMessage,
    PositionMessage,
    PropertyMessage,
    ServerMessage,
    StateMessage,
    ValuesMessage,
    WarningMessage,
)
from .values import all_values, read_values


def encode_event(event: events.Event) -> ServerMessage | None:
    """The message of an event, None for those the page has no use for. A `model` message
    comes from `EventEncoder`, which adds the values of the elements it adds."""
    match event:
        case events.StateChanged(old=old, new=new, pending=pending):
            return StateMessage(old=old.value_nick, new=new.value_nick, pending=pending.value_nick)
        case events.PropertyChanged(path=path, element=element, property=prop, value=value):
            return PropertyMessage(path=path, element=element, property=prop, value=value)
        case events.Eos():
            return EosMessage()
        case events.ElementError(error=error):
            return ErrorMessage(source=error.source, message=error.message, debug=error.debug)
        case events.ElementWarning(source=source, message=message, debug=debug):
            return WarningMessage(source=source, message=message, debug=debug)
        case events.Position(position=position, duration=duration):
            return PositionMessage(position=position, duration=duration)
        case events.CommandsChanged(unavailable=unavailable):
            return CommandsMessage(unavailable=unavailable)
        case events.GraphChanged(graph=graph):
            return GraphMessage(graph=graph)
        case events.HistoryChanged(history=history):
            return HistoryMessage(history=history)
    return None  # Message, ModelChanged


class EventEncoder:
    """The messages of one subscriber of `player`: `snapshot()` first, then `encode()` for
    each event. A `model` message gets the `values` of the elements it adds."""

    def __init__(self, player: Player) -> None:
        self.player = player
        self._known: set[str] = set()  # the elements whose values the subscriber has

    def snapshot(self) -> list[ServerMessage]:
        """The model, the values, the graph and the history, and the error that stopped the
        pipeline, if any: a page may load after it."""
        model = self.player.describe()
        self._known = set(model.elements)
        messages: list[ServerMessage] = [
            ModelMessage(model=model),
            ValuesMessage(values=all_values(self.player)),
            GraphMessage(graph=self.player.graph()),
            HistoryMessage(history=self.player.history),
        ]
        error = self.player.error
        if error is not None and (message := encode_event(events.ElementError(error))) is not None:
            messages.append(message)
        return messages

    def encode(self, event: events.Event) -> ServerMessage | None:
        """The message of `event`, None for those that have none."""
        if isinstance(event, events.ModelChanged):
            elements = set(event.model.elements)
            values = _element_values(self.player, event.model, elements - self._known)
            self._known = elements
            return ModelMessage(model=event.model, values=values)
        return encode_event(event)


def _element_values(player: Player, model: PlayerSpec, keys: set[str]) -> dict[str, Any]:
    """`{path: value}` of the readable properties of the elements `keys` of `model`."""
    values: dict[str, Any] = {}
    for key in keys:
        paths = [p.path for p in model.elements[key].properties.values() if p.readable]
        try:
            values |= read_values(player, {path: path for path in paths})
        except UnknownNameError:
            continue  # gone again since the model, or renamed by a namesake: a later one says
    return values
