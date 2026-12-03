"""The `perf` feature: measure a running pipeline with GStreamer's own tracers, for the live
page (`perf.summary`) and for CI (the artifacts of `out`).

Python never runs on a streaming thread for it: the `Collector` of
`mixtape.features.perf.collect` reads the records of the core `latency` and `stats` tracers
from GStreamer's ring buffer logger, and asks the gst-plugins-rs tracers to write theirs to a
file (`write-log`)."""

import asyncio
import logging
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any

import gi
from pydantic import Field, JsonValue, PositiveFloat

gi.require_version("Gst", "1.0")
from gi.repository import Gst

from ...exceptions import FeatureError
from ...model import command, prop
from ...perf import Window
from ...perf.parse import RUST
from ...perf.threads import name_thread
from .. import Feature
from ..tracers import _name
from .collect import CORE, Collector, prepare
from .record import Recorder
from .trial import Trial, run

if TYPE_CHECKING:
    from ...player import Player

logger = logging.getLogger(__name__)

_WORKER = ThreadPoolExecutor(1, "mixtape-perf", initializer=name_thread)
"""The thread that reads the log and writes the windows, off the event loop: named, so that
what it uses is perf's and not in `thread.cpu`"""


def _keys(player: "Player") -> dict[str, str]:
    """The key of each element whose name the tracers report but which the player knows by
    another key: elements of the same name in different bins (`a.q`, `b.q`) keep their name,
    which does not say which of them it is."""
    keys: dict[str, str | None] = {}
    for key, element in player.element_keys().items():
        name = element.get_name()
        keys[name] = None if name in keys else key
    return {name: key for name, key in keys.items() if key is not None and key != name}


def _types(elements: Iterable[Gst.Element]) -> dict[str, str]:
    """The GType name of each element, by its name, as `stats` gives it in `new-element`."""
    return {e.get_name(): e.__gtype__.name for e in elements}


class Perf(Feature):
    """Measure the pipeline with GStreamer's own tracers: the core `latency` (elements and
    whole pipeline) and `stats` (buffers per pad), and the gst-plugins-rs `queue-levels`,
    `buffer-lateness` and `pad-push-timings` when they are installed. Their samples, and the
    CPU of the process, make a window every `interval` seconds, published as `perf.summary`.
    With `out`, a folder gets every sample, every window and the statistics of the whole run
    (see `mixtape.perf.Artifacts`).

    The core tracers write to the debug log only: it turns on its `GST_TRACER` category at level
    7 (unless `GST_DEBUG` names it) and reads the log from GStreamer's ring buffer logger, in
    memory, instead of its default logger, and echoes the lines that are not the tracers' to
    where that would: stderr, or the `GST_DEBUG_FILE` of the environment. When other code
    removed the default logger first, as sentry-gst does, it echoes nothing. It leaves out the
    warning `No value transform to serialize field 'gerror'`, which `stats` causes as it
    records an error message.

    Tracers are created by `Gst.init` and never later, one of each per process: build the
    player with `Player.from_description` or `mixtape run`, first in the process. They are
    one per process, not one per player, so one player at a time can measure: two players
    with `perf` in one process each record the samples of both pipelines, and two elements of
    the same name are one subject. Run them in two processes to measure them apart.
    """

    name = "perf"
    own_tracers = (*(_name(entry) for entry in CORE), *RUST)

    def __init__(self, out: Path | None = None, interval: PositiveFloat = 1.0) -> None:
        self.out = out
        """The folder of the artifacts, or None for none"""
        self.interval = interval
        """Seconds per window"""
        self._recorder: Recorder | None = None
        self._summary: Window | None = None
        self._graph: dict[str, Any] | None = None  # for the report: the latest snapshot
        self._snapshot_failed = False
        # the elements checked for a record of their creation: those of the pipeline when last
        # checked, so that one a bin makes again under the same name is new
        self._checked: set[Gst.Element] = set()
        self._trialing = False

    def prepare(self) -> None:
        prepare()

    def initialised(self) -> None:
        Collector.get()  # before the pipeline's elements: their names are in the log

    def check(self, player: "Player") -> None:
        elements = list(player.element_keys().values())
        self._checked = set(elements)
        unknown = Collector.get().unknown(_types(elements), [e.get_name() for e in elements])
        if unknown:
            raise FeatureError(
                f"The feature 'perf' has no record of the creation of "
                f"{', '.join(map(repr, unknown))}: the pipeline was built before it set up the "
                "debug log, so its measures would have no names; build the player with "
                "Player.from_description or `mixtape run`"
            )

    def attach(self, player: "Player") -> None:
        self._recorder = Recorder(self.out, interval=self.interval)
        self._snapshot_failed = False
        self._snapshot(player)
        self.spawn(self._poll(player))

    def detach(self, player: "Player") -> None:
        self._summary = None
        self._checked = set()
        recorder, self._recorder = self._recorder, None
        assert recorder is not None  # `attach` ran
        try:  # what the run did since the last window, and its end
            recorder.window(_keys(player))
        finally:
            if lost := recorder.lost:
                logger.warning(
                    "perf lost debug log lines %d times during the run: some tracer records "
                    "are missing from its numbers",
                    lost,
                )
            recorder.finish(
                {
                    "pipeline": player.pipeline_description,
                    "interval": self.interval,
                    "graph": self._graph,
                }
            )
            self._graph = None

    async def _poll(self, player: "Player") -> None:
        loop = asyncio.get_running_loop()
        due = loop.time()
        failed = False
        while True:
            due += self.interval
            await asyncio.sleep(max(due - loop.time(), 0))
            try:
                keys = _keys(player)
                await self._check_added(player)
                self._snapshot(player)
                assert self._recorder is not None
                self._summary = await loop.run_in_executor(_WORKER, self._recorder.window, keys)
                self.notify("summary")
            except Exception:  # a full disk, say: the next window may work, the poll goes on
                if not failed:  # once a run, not every window
                    logger.exception("perf could not close a window")
                failed = True

    async def _check_added(self, player: "Player") -> None:
        """Warn once for each element added since `check` that was made before the collector
        started: a decodebin's are not, but one the application made early and adds late is."""
        elements = list(player.element_keys().values())
        added = {e.get_name() for e in elements if e not in self._checked}
        self._checked = set(elements)
        if not added:
            return
        loop = asyncio.get_running_loop()
        live = _types(elements)  # of the elements, here: the worker only reads the log
        unknown = await loop.run_in_executor(_WORKER, Collector.get().unknown, live, added)
        if self._recorder is not None and self._recorder.lost:
            return  # the lines lost may have had their creation: the reader warned of those
        for name in unknown:
            logger.warning(
                "perf has no record of the creation of %r, under that name or as a renamed "
                "element of its type, added to the pipeline after it started: it was made "
                "before perf set up the debug log, so its pad measures carry a tracer's "
                "index instead of its name",
                name,
            )

    def _snapshot(self, player: "Player") -> None:
        """Keep the pipeline's graph for the report of `out`, as of now: each window takes one,
        as elements come with the stream (a decodebin's) and caps with negotiation, and both
        are gone by `detach`, in NULL."""
        if self.out is None:
            return
        try:
            self._graph = player.graph().model_dump()
        except Exception:
            if not self._snapshot_failed:  # once a run, not every window
                logger.exception("perf could not snapshot the pipeline's graph for its report")
            self._snapshot_failed = True

    def _trial_refusal(self) -> bool | str:
        if self._recorder is None:
            return "perf is not attached to a running player"
        if self._trialing:
            return "a trial is already running"
        if self.player is None or self.player.state != Gst.State.PLAYING:
            return "the pipeline is not playing"
        if self.player.ended:
            return "the stream ended: play it again first"
        return True

    @command(when=_trial_refusal)
    async def trial(
        self,
        set: Annotated[
            dict[str, JsonValue], Field(description="The values to try, by property path")
        ],
        seconds: Annotated[float, Field(gt=0, le=15, description="The length of each phase")] = 5,
        settle: Annotated[
            float, Field(ge=0, le=5, description="Seconds to wait after a change, not measured")
        ] = 1,
        keep: Annotated[bool, Field(description="Keep the change instead of reverting it")] = False,
    ) -> Trial:
        """Try property changes on the playing pipeline, measuring before, during and after.

        The values of `set` are applied in order and put back (unless `keep`) once `during` is
        measured; each phase measures `seconds` after `settle` seconds that are not counted. It
        reverts when the pipeline stops playing, reaches its end or fails, and when the call is
        cancelled. `changes` is what the change did; `drift`, how much the measure moves with
        nothing changed: the noise to hold `changes` against."""
        assert self.player is not None  # the check says so
        self._trialing = True
        try:
            return await run(self.player, _WORKER, _keys, set, seconds, settle, keep)
        finally:
            self._trialing = False

    @prop
    def summary(self) -> Window | None:
        """The statistics of the last window, by metric and subject, while attached"""
        return self._summary
