"""What the `logs` tool reads: a bounded store of the process's Python log records, the bus
events of the player and GStreamer's debug lines, and the debug levels it raises for a while.

GStreamer's lines come only from the ring buffer logger's tail, on its poll thread
(`mixtape.features.perf.reader`): no Python runs on a streaming thread to get them."""

import asyncio
import fnmatch
import logging
import os
import re
import threading
import time
import traceback
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

import gi

gi.require_version("Gst", "1.0")
from gi.repository import Gst

from ... import events
from ...events import EventStream

Source = Literal["all", "python", "bus", "gst"]
LevelName = Literal["error", "warning", "fixme", "info", "debug", "log", "trace"]

LEVELS: dict[str, int] = {
    "error": 1,
    "warning": 2,
    "warn": 2,
    "fixme": 3,
    "info": 4,
    "debug": 5,
    "log": 6,
    "trace": 7,
    "memdump": 9,
}
"""GStreamer's levels by name, lowercased: the scale of the store, Python's records included"""
LABELS = {1: "ERROR", 2: "WARN", 3: "FIXME", 4: "INFO", 5: "DEBUG", 6: "LOG", 7: "TRACE"}

STORE_SIZE = 5000
"""Entries the store keeps; older ones are dropped"""
TEXT_CAP = 500
"""Characters of an entry's text"""
LIMIT = 200
"""The most entries one call returns"""
BUDGET = 16_000
"""Characters of the entries one call returns: the oldest are left out beyond it"""
MAX_SECONDS = 60.0
"""The longest a raised debug level lasts"""
SAFE_LEVEL = 4
"""The highest debug level the assistant sets without asking: INFO"""
TRACER = "GST_TRACER"


@dataclass(frozen=True, slots=True)
class Entry:
    t: float
    """`time.monotonic()` when it came"""
    source: Literal["python", "bus", "gst"]
    level: int
    text: str


def _python_level(levelno: int) -> int:
    if levelno >= logging.ERROR:
        return 1
    if levelno >= logging.WARNING:
        return 2
    return 4 if levelno >= logging.INFO else 5


class LogStore:
    """The last `STORE_SIZE` entries, from any thread: Python's log records come on the thread
    that logs, GStreamer's lines on the tail's poll thread, the bus events on the loop."""

    def __init__(self, size: int = STORE_SIZE) -> None:
        self._entries: deque[Entry] = deque(maxlen=size)
        self._lock = threading.Lock()
        self.start = time.monotonic()
        self.handler = _Handler(self)
        """The `logging.Handler` that adds the records of the logger it is added to"""

    def add(self, source: Literal["python", "bus", "gst"], level: int, text: str) -> None:
        entry = Entry(time.monotonic(), source, level, text[:TEXT_CAP])
        with self._lock:
            self._entries.append(entry)

    def add_gst_lines(self, lines: Sequence[str]) -> None:
        """Add the debug log lines of a read of the ring tail (its listener): `time pid thread
        LEVEL category file:line:function:<object> message`, a line with no time continuing
        the message before it."""
        parsed: list[tuple[int, str]] = []
        for line in lines:
            fields = line.split(None, 4)
            if len(fields) == 5 and fields[3].lower() in LEVELS and ":" in fields[0]:
                parsed.append((LEVELS[fields[3].lower()], fields[4]))
            elif parsed:
                level, text = parsed[-1]
                parsed[-1] = (level, f"{text}\n{line}")
        for level, text in parsed:
            self.add("gst", level, text)

    async def follow(self, stream: EventStream) -> None:
        """Add the bus events of `stream` until it ends: the pipeline's state changes, its
        end of stream, its errors and its warnings."""
        async for event in stream:
            match event:
                case events.StateChanged(old=old, new=new, pending=pending):
                    text = f"pipeline state {old.value_nick} -> {new.value_nick}"
                    if pending != Gst.State.VOID_PENDING:
                        text += f" (pending {pending.value_nick})"
                    self.add("bus", 4, text)
                case events.Eos():
                    self.add("bus", 4, "end of stream")
                case events.ElementError(error=error):
                    debug = f" ({error.debug})" if error.debug else ""
                    self.add("bus", 1, f"error from {error.source}: {error.message}{debug}")
                case events.ElementWarning(source=source, message=message, debug=debug):
                    more = f" ({debug})" if debug else ""
                    self.add("bus", 2, f"warning from {source}: {message}{more}")

    def query(
        self,
        source: Source = "all",
        level: LevelName = "trace",
        match: str | None = None,
        since: float | None = None,
        limit: int = 50,
    ) -> str:
        """The newest `limit` entries that match, as text lines, newest last, under a header
        that says how many matched."""
        now = time.monotonic()
        with self._lock:
            entries = list(self._entries)
        if source != "all":
            entries = [e for e in entries if e.source == source]
        entries = [e for e in entries if e.level <= LEVELS[level]]
        if since is not None:
            entries = [e for e in entries if e.t >= now - since]
        if match:  # a substring, not a regular expression, which could take the loop for long
            needle = match.casefold()
            entries = [e for e in entries if needle in e.text.casefold()]
        shown: list[str] = []
        size = 0
        for e in reversed(entries[-max(1, min(limit, LIMIT)) :]):
            text = e.text.replace("\n", " | ")
            label = LABELS.get(e.level, str(e.level))
            line = f"+{e.t - self.start:.3f}s {e.source} {label} {text}"
            if size + len(line) > BUDGET:
                break
            shown.append(line)
            size += len(line) + 1
        header = (
            f"{len(entries)} entries matched, showing the last {len(shown)}, newest last; "
            f"times are seconds since the assistant started, now +{now - self.start:.3f}s"
        )
        return "\n".join([header, *reversed(shown)])


class _Handler(logging.Handler):
    def __init__(self, store: LogStore) -> None:
        super().__init__()
        self.store = store

    def emit(self, record: logging.LogRecord) -> None:
        try:
            text = f"{record.name}: {record.getMessage()}"
            if record.exc_info and record.exc_info[1] is not None:
                text += " | " + "".join(traceback.format_exception_only(record.exc_info[1])).strip()
            self.store.add("python", _python_level(record.levelno), text)
        except Exception:
            self.handleError(record)


def parse_levels(text: str) -> list[tuple[str, int]]:
    """The `name:level` entries of a `GST_DEBUG`-style list, such as `queue:5,basesrc:4`; the
    level is a number or a name. Raises `ValueError` with what is wrong."""
    entries: list[tuple[str, int]] = []
    for item in filter(None, (part.strip() for part in text.split(","))):
        name, sep, level = item.rpartition(":")
        if not sep or not re.fullmatch(r"[\w*?.-]+", name):
            raise ValueError(f"{item!r} is not CATEGORY:LEVEL, as in queue:5")
        if fnmatch.fnmatchcase(TRACER, name):
            raise ValueError(
                f"{name!r} covers {TRACER}, which perf reads: name the categories you need"
            )
        if level.isdecimal() and 0 <= int(level) <= 9:
            entries.append((name, int(level)))
        elif level.lower() in LEVELS:
            entries.append((name, LEVELS[level.lower()]))
        else:
            raise ValueError(f"{level!r} is not a debug level: 0 to 9, or a name such as debug")
    if not entries:
        raise ValueError("No CATEGORY:LEVEL given, as in queue:5")
    return entries


def _tracer_level() -> Gst.DebugLevel | None:
    """The level of the `GST_TRACER` category, or None before it exists."""
    for category in Gst.debug_get_all_categories():
        if category.get_name() == TRACER:
            return category.get_threshold()
    return None


class DebugLevels:
    """GStreamer debug levels raised for a while: each category's goes back by itself, to what
    the user's `GST_DEBUG` set, when its time is up. One timer per category: setting it again
    replaces it."""

    def __init__(self) -> None:
        self._timers: dict[str, tuple[int, asyncio.TimerHandle]] = {}

    def set(self, entries: Sequence[tuple[str, int]], seconds: float) -> float:
        """Set the levels for `seconds`, at most `MAX_SECONDS`; returns the seconds."""
        seconds = min(max(seconds, 0.0), MAX_SECONDS)
        loop = asyncio.get_running_loop()
        for name, level in entries:
            if (old := self._timers.pop(name, None)) is not None:
                old[1].cancel()
            Gst.debug_set_threshold_for_name(name, Gst.DebugLevel(level))
            self._timers[name] = (level, loop.call_later(seconds, self._reset, name))
        return seconds

    def _reset(self, name: str) -> None:
        """Remove the level of `name`, then set again the user's `GST_DEBUG`, which that
        removed when it named the same category, and the levels still raised. `GST_TRACER`
        keeps its level: perf sets it, and a wildcard of `GST_DEBUG` set again would lower it."""
        tracer = _tracer_level()
        self._timers.pop(name, None)
        Gst.debug_unset_threshold_for_name(name)
        if env := os.environ.get("GST_DEBUG"):
            Gst.debug_set_threshold_from_string(env, False)
        for other, (level, _) in self._timers.items():
            Gst.debug_set_threshold_for_name(other, Gst.DebugLevel(level))
        if tracer is not None and _tracer_level() != tracer:
            Gst.debug_set_threshold_for_name(TRACER, tracer)

    @property
    def raised(self) -> dict[str, int]:
        """The levels raised now, by category"""
        return {name: level for name, (level, _) in self._timers.items()}

    def close(self) -> None:
        """Set every level back now."""
        for name, (_, timer) in list(self._timers.items()):
            timer.cancel()
            self._reset(name)
