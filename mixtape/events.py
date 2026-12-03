"""Events a [`Player`][mixtape.Player] publishes, and the stream subscribers read them from."""

import asyncio
from dataclasses import dataclass
from typing import Any, Self

import gi

gi.require_version("Gst", "1.0")
from gi.repository import Gst

from .exceptions import PlayerPipelineError
from .spec import GraphSpec, HistorySpec, PlayerSpec


@dataclass(frozen=True, slots=True)
class Event:
    """Base class of every event published by a `Player`."""


@dataclass(frozen=True, slots=True)
class StateChanged(Event):
    """The pipeline itself changed state."""

    old: Gst.State
    new: Gst.State
    pending: Gst.State


@dataclass(frozen=True, slots=True)
class Eos(Event):
    """End of stream."""


@dataclass(frozen=True, slots=True)
class ElementError(Event):
    """A pipeline error. The player has already set the pipeline to NULL."""

    error: PlayerPipelineError


@dataclass(frozen=True, slots=True)
class ElementWarning(Event):
    """A pipeline warning."""

    source: str
    message: str
    debug: str | None


@dataclass(frozen=True, slots=True)
class PropertyChanged(Event):
    """A property changed: an exposed element's, on whatever thread changed it, or a
    computed one, published on the loop by [`Player.notify`][mixtape.Player.notify].

    `path` is the element path (`enc.bitrate`, or `a.enc.bitrate` when the element name
    is not unique); aliases map to it via `PropSpec.target`. The element's key is fixed
    when the player starts watching it. A computed property (`feature.name`) and the
    built-in `ended`, published whenever the stream reaches its end or starts again, have no
    element: `element` and `property` are None.
    """

    path: str
    element: str | None
    property: str | None
    value: Any
    """The JSON-friendly value, as [`Player.get`][mixtape.Player.get] returns it"""


@dataclass(frozen=True, slots=True)
class Position(Event):
    """The playback position or duration changed, in seconds as
    [`Player.get`][mixtape.Player.get] returns them.

    Only streams made with [`Player.events(position=True)`][mixtape.Player.events] receive it.
    """

    position: float | None
    duration: float | None


@dataclass(frozen=True, slots=True)
class GraphChanged(Event):
    """The pipeline's shape changed: elements came or went (decodebin's), pads came or went,
    links or caps changed. The changes of
    [`Player.shape_interval`][mixtape.Player.shape_interval] come as one event, published only
    when the graph differs from the one before."""

    graph: GraphSpec
    """The graph as of now, as [`Player.graph`][mixtape.Player.graph] returns it"""


@dataclass(frozen=True, slots=True)
class ModelChanged(Event):
    """The elements the model exposes changed, or their keys did (a namesake in another bin
    makes `q` `a.q`). Published with the [`GraphChanged`][mixtape.events.GraphChanged] of the same
    change."""

    model: PlayerSpec
    """The model as of now, as [`Player.describe`][mixtape.Player.describe] returns it"""


@dataclass(frozen=True, slots=True)
class CommandsChanged(Event):
    """The commands that cannot run changed: published when the map of
    [`Player.unavailable()`][mixtape.Player.unavailable] differs from the last one."""

    unavailable: dict[str, str]
    """The commands that cannot run now, with the reason"""


@dataclass(frozen=True, slots=True)
class HistoryChanged(Event):
    """The player's history changed: a change was recorded or merged, undone, redone or
    reverted."""

    history: HistorySpec
    """The history as of now, as [`Player.history`][mixtape.Player.history] returns it"""


@dataclass(frozen=True, slots=True)
class Message(Event):
    """Any bus message, published after the specific event (if any) for it."""

    message: Gst.Message


class EventStream:
    """Async iterator over the events published after it was created.

    It ends when the player is torn down or `close()` is called, after
    the events already queued have been read.
    """

    def __init__(self, streams: set["EventStream"], positions: bool = False) -> None:
        self._streams = streams
        self.positions: bool = positions
        """Whether it also receives `Position` events"""
        self._queue: asyncio.Queue[Event | None] = asyncio.Queue()
        streams.add(self)

    def __aiter__(self) -> Self:
        return self

    async def __anext__(self) -> Event:
        event = await self._queue.get()
        if event is None:
            self._queue.put_nowait(None)  # any other reader of this stream ends too
            raise StopAsyncIteration
        return event

    def put(self, event: Event) -> None:
        self._queue.put_nowait(event)

    def close(self) -> None:
        """Stop receiving events; the iteration ends once the queued ones are read."""
        if self in self._streams:
            self._streams.remove(self)
            self._queue.put_nowait(None)


class Broadcast:
    """Fan out events to any number of [`EventStream`][mixtape.events.EventStream] subscribers."""

    def __init__(self) -> None:
        self._streams: set[EventStream] = set()

    def subscribe(self, positions: bool = False) -> EventStream:
        return EventStream(self._streams, positions)

    @property
    def wants_positions(self) -> bool:
        """Whether an open stream receives `Position` events"""
        return any(stream.positions for stream in self._streams)

    def publish(self, event: Event) -> None:
        for stream in tuple(self._streams):
            if stream.positions or not isinstance(event, Position):
                stream.put(event)

    def close(self) -> None:
        """End every subscriber's iteration."""
        for stream in tuple(self._streams):
            stream.close()
