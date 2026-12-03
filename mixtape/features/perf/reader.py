"""A thread that polls GStreamer's ring-buffer logger: it parses the tracer records and echoes
the other lines, so Python never runs on a streaming thread to get them.

The ring buffer logger keeps the last bytes each thread logged in memory (the default logger
and a file would write every line out, a gigabyte an hour for a video pipeline) and gives the
whole ring on each call, so the tail keeps the last line it saw of each thread.

There is one ring buffer logger per process, so one tail: `shared_tail()`, which perf's collector
and the assistant of `mixtape run --assistant` both read."""

import atexit
import contextlib
import logging
import os
import re
import sys
import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from operator import itemgetter
from typing import TextIO

import gi

gi.require_version("Gst", "1.0")
from gi.repository import Gst

from ...perf.metrics import Sample
from ...perf.parse import TracerLog
from ...perf.threads import name_thread

logger = logging.getLogger(__name__)

RING = 4 << 20
"""Bytes the ring buffer logger keeps of each thread. A WebRTC call (`examples/webrtc_client.py`,
320x240) has a thread log up to 1.6 MB of tracer records between two reads, which a ring of
1 MiB lost; each read copies every ring whole, so a bigger one costs a little more each time"""
TIMEOUT = 5
"""Seconds without a line after which the logger forgets the ring of a thread"""
POLL = 0.25
"""Seconds between two reads of the rings"""

_TIME = re.compile(r"\d+:\d\d:\d\d\.\d{9} ")  # a message starts with its time: `H:MM:SS.nnnnnnnnn`
_START = re.compile(_TIME.pattern, re.MULTILINE)  # at the start of a line


def _noise(line: str) -> bool:
    """Whether `line` is the warning GStreamer logs as the `stats` tracer records a message with
    an error, which perf leaves out: `No value transform to serialize field 'gerror' of type
    'GError'`. perf ignores those records, so the warning is noise of its own."""
    return " gststructure.c:" in line and line.endswith(" of type 'GError'")


def _logs() -> list[str]:
    return list(Gst.debug_ring_buffer_logger_get_logs())


def _echo() -> TextIO | None:
    """Where the tail writes the lines of the debug log that are not the tracers': where
    GStreamer's default logger writes, stderr or the user's `GST_DEBUG_FILE` (`-` is stdout,
    `%p` the process id), which GStreamer opened at its start. None for a `GST_DEBUG_FILE`
    with a `%r`, a random number it does not tell: the default logger stays, writing the
    tracer records there as well."""
    path = os.environ.get("GST_DEBUG_FILE")
    if not path:
        return sys.stderr
    if path == "-":
        return sys.stdout
    if "%r" in path:
        return None
    try:
        return open(path.replace("%p", str(os.getpid())), "a", encoding="utf-8", errors="replace")
    except OSError:  # GStreamer could not open it either, and writes to stderr
        return sys.stderr


LineListener = Callable[[Sequence[str]], None]
"""Called on the poll thread with the lines of a read that are not the tracers', oldest first"""


class RingTail:
    """Poll the ring buffer logger on a daemon thread, feeding `parser` the lines of the
    `GST_TRACER` category and writing the others to `echo`, if any.

    With `echo` it installs the logger and removes GStreamer's default one, which would
    write the same lines to stderr, so `echo` is where they go; without it the default logger
    stays (a `GST_DEBUG_FILE` whose name it cannot tell). When other code removed the default
    logger first (sentry-gst does, and raises the levels for its own logger), `echo` stands in
    for none and is dropped: GStreamer would print nothing. `get_logs` is where the rings come
    from, one string per thread: the logger's, unless given (the tests do), which then is not
    installed.

    GStreamer drops the oldest lines of a ring that is full: when the line a ring was read up to
    is gone from a ring nearly as big as `size`, the lines after it are lost, and `lost` counts
    it. `take` reads the rings first, so it has every record written before it was called.

    `add_listener` adds a function that gets the other lines of each read too, with or without
    `echo`, on the thread that reads (the poll thread, or one that calls `take`), never on a
    streaming thread."""

    def __init__(
        self,
        echo: TextIO | None,
        get_logs: Callable[[], list[str]] | None = None,
        size: int = RING,
        poll: float = POLL,
    ) -> None:
        self.echo = echo
        self.parser = TracerLog()
        self.size = size
        self.lost = 0
        """Times a ring dropped lines before they were read, since the last `collect(True)`"""
        self._get_logs = get_logs or _logs
        self._last: dict[str, str] = {}  # thread: the last line of its ring that was read
        self._warned = False
        self._failed = False
        self._listeners: list[LineListener] = []
        self._failed_listeners: set[LineListener] = set()  # that raised: logged once
        self._lock = threading.Lock()  # the parser, `_last` and the listeners
        if get_logs is None:
            Gst.debug_add_ring_buffer_logger(size, TIMEOUT)
            if echo is not None and not Gst.debug_remove_log_function(None):
                self.echo = None  # the default logger was gone already
        self._interval = poll
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="mixtape-perf-log", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        name_thread()
        while not self._stop.wait(self._interval):
            try:
                self.catch_up()
            except Exception:  # the thread has to outlive it: every `take` reads as well
                if not self._failed:  # once, not every poll
                    self._failed = True
                    logger.exception("perf could not read GStreamer's debug log")

    @staticmethod
    def _last_message(text: str) -> int:
        """Where the last message of a ring starts, which has a message at its start. A message
        is a line with its time and the lines after it that have none: the ring keeps the
        newlines of a message (`multi\nline\n` is stored as `…: multi\nline\n\n`)."""
        pos = len(text)
        while pos > 0:
            pos = text.rfind("\n", 0, pos - 1) + 1
            if _TIME.match(text, pos):
                return pos
        return 0

    def _read(self) -> None:
        """Handle the lines logged since the last read, oldest first."""
        fresh: list[tuple[tuple[int, str], str]] = []  # (time, line), of the rings together
        last: dict[str, str] = {}
        for text in self._get_logs():
            # a full ring starts anywhere in a message: what comes before the first one is not
            # of a thread we can tell
            if (first := _START.search(text)) is None:
                continue
            text = text[first.start() :]
            fields = text[:400].split(None, 3)
            thread = fields[2] if len(fields) > 2 else ""
            last[thread] = text[self._last_message(text) :]  # whole, and unique: it has its time
            seen = self._last.get(thread)
            if seen is not None and (at := text.rfind(seen)) >= 0:
                text = text[at + len(seen) :]
            elif seen is not None and len(text) >= self.size * 3 // 4:
                self._overflow()  # a ring far under its size is a new thread of the same name
            key = (0, "")
            for line in text.split("\n")[:-1]:
                if (stamp := _TIME.match(line)) is not None:  # one without continues the message
                    key = (stamp.end(), line[: stamp.end()])
                fresh.append((key, line))
        self._last = last  # a thread whose ring is gone is forgotten
        fresh.sort(key=itemgetter(0))
        others = [line for _, line in fresh if not self.parser.line(line) and not _noise(line)]
        if others and self.echo is not None:
            self.echo.writelines(line + "\n" for line in others)
            self.echo.flush()
        if others:
            for listener in self._listeners:
                try:
                    listener(others)
                except Exception:
                    if listener not in self._failed_listeners:  # once, not every poll
                        self._failed_listeners.add(listener)
                        logger.exception("A listener of GStreamer's debug log failed")

    def add_listener(self, listener: LineListener) -> None:
        """Call `listener` with the lines that are not the tracers' from the next read on."""
        with self._lock:
            self._listeners.append(listener)

    def remove_listener(self, listener: LineListener) -> None:
        """Stop calling `listener`; once this returns, it is not running either."""
        with self._lock:
            if listener in self._listeners:
                self._listeners.remove(listener)
            self._failed_listeners.discard(listener)

    def _overflow(self) -> None:
        self.lost += 1
        if not self._warned:  # once a run, not every poll
            self._warned = True
            logger.warning(
                "perf lost debug log lines: GStreamer logged more than %d bytes of a thread "
                "between two reads, so some tracer records are missing",
                self.size,
            )

    def catch_up(self) -> None:
        """Read what is logged now."""
        with self._lock:
            self._read()

    def collect(self, on: bool) -> None:
        """Start keeping samples from now on (forgetting those before), or stop."""
        with self._lock:
            self._read()
            self.parser.collecting = on
            self.parser.reset()
            if on:
                self.lost, self._warned = 0, False

    def unknown(self, live: Mapping[str, str], names: Iterable[str]) -> list[str]:
        """Read what is logged now, then the element `names` the parser knows no creation of,
        relabelling the renamed ones (see `TracerLog.unknown`)."""
        with self._lock:
            self._read()
            return self.parser.unknown(live, names)

    def take(self) -> tuple[list[Sample], dict[str, tuple[int, int]]]:
        """Read what is logged now, then the parser's samples and counts since the last call
        (see `TracerLog.take`)."""
        with self._lock:
            self._read()
            return self.parser.take()

    def close(self) -> None:
        """Read what is left, then stop the thread."""
        self.catch_up()
        self._stop.set()
        self._thread.join()


_shared: RingTail | None = None
_shared_lock = threading.Lock()


def shared_tail() -> RingTail:
    """The tail of the process's ring buffer logger, which the first call installs: it echoes
    the lines that are not the tracers' where GStreamer's default logger would have written
    them (see `_echo`), and reads what is left when the process exits."""
    global _shared
    with _shared_lock:
        if _shared is None:
            _shared = RingTail(_echo())
            atexit.register(_close_shared, _shared)
        return _shared


def _close_shared(tail: RingTail) -> None:
    with contextlib.suppress(Exception):
        tail.close()  # echoes the last lines
