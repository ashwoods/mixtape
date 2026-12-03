"""`perf.trial`: change properties of a running pipeline, measure before, during and after, put
them back, and say what got better or worse.

Everything here runs on the loop, and the reading of the log on the worker thread of the
feature: no Python runs on a streaming thread."""

import asyncio
import logging
from collections.abc import Callable
from concurrent.futures import Executor
from typing import TYPE_CHECKING, Any

import gi
from pydantic import BaseModel, JsonValue

gi.require_version("Gst", "1.0")
from gi.repository import Gst

from ... import events
from ...exceptions import CommandError, MixTapeError
from ...perf import METRICS, Window
from ...perf.compare import compare
from ...player.history import origin
from .record import Recorder

if TYPE_CHECKING:
    from ...player import Player

logger = logging.getLogger(__name__)

STEP = 0.1
"""The longest the trial waits before it looks at the pipeline again, in seconds"""
INTERVAL = 1e-3
"""The interval of the recorder of a trial: so short that every phase's window has its own
rates"""


class Change(BaseModel):
    """A statistic of one metric and subject that changed more than noise and its unit's floor"""

    metric: str
    subject: str
    """The element, pad (`element:pad`) or link (`source→sink`) it measures, or `process`"""
    stat: str
    """`p95` or `max`"""
    unit: str
    base: float
    """The value before"""
    new: float
    """The value after"""


class Comparison(BaseModel):
    """What changed between two phases, the biggest first. Only metrics where a higher value
    is worse are compared, by their p95 and max."""

    regressions: list[Change]
    """Got worse"""
    improvements: list[Change]
    """Got better"""
    compared: int
    """How many values were compared: 0 means the phases had nothing in common to compare"""


class Windows(BaseModel):
    """The statistics of each phase, by metric and subject"""

    before: Window
    during: Window
    after: Window | None
    """None when the change was kept"""


class Trial(BaseModel):
    """What a trial measured"""

    set: dict[str, JsonValue]
    """The values tried, by property path"""
    previous: dict[str, JsonValue]
    """The values the properties had before"""
    kept: bool
    """Whether the change was kept instead of reverted"""
    seconds: float
    """The length of each phase"""
    settle: float
    """Seconds waited after each change, not measured"""
    changes: Comparison
    """Before against during: what the change did"""
    drift: Comparison | None
    """Before against after, with the change reverted: how much the measure moves with nothing
    changed, which is the noise to hold `changes` against. None when the change was kept."""
    windows: Windows


class Interrupted(Exception):
    """The pipeline stopped being what the trial measures: the reason."""


def _document(window: Window) -> dict[str, Any]:
    """A window as the `summary.json` of a run that `compare` reads."""
    return {
        "metrics": {
            metric: {
                "unit": METRICS[metric].unit,
                "subjects": {subject: stat.model_dump() for subject, stat in subjects.items()},
            }
            for metric, subjects in window.metrics.items()
            if metric in METRICS
        }
    }


def _compare(base: Window, new: Window) -> Comparison:
    return Comparison.model_validate(compare(_document(base), _document(new), "run"))


def _stopped(player: "Player") -> str | None:
    """Why the pipeline is not playing, None while it is."""
    if (error := player.error) is not None:
        return f"the pipeline failed: {error}"
    if (state := player.state) != Gst.State.PLAYING:
        return f"the pipeline is {state.value_nick.upper()}, not PLAYING"
    return None


def _interruption(player: "Player", event: events.Event) -> str | None:
    match event:
        case events.Eos():
            return "the pipeline reached the end of the stream"
        case events.ElementError(error=error):
            return f"the pipeline failed: {error}"
        case events.StateChanged(new=new) if new != Gst.State.PLAYING:
            return _stopped(player) or f"the pipeline went to {new.value_nick.upper()}"
    return None


async def _wait(player: "Player", stream: events.EventStream, seconds: float) -> None:
    """Wait `seconds`, in steps, and raise `Interrupted` when the pipeline stops playing,
    reaches its end or fails."""
    loop = asyncio.get_running_loop()
    end = loop.time() + seconds
    while True:
        if (reason := _stopped(player)) is not None:
            raise Interrupted(reason)
        left = end - loop.time()
        if left <= 0:
            return
        try:
            event = await asyncio.wait_for(anext(stream), min(left, STEP))
        except TimeoutError:
            continue
        except StopAsyncIteration:
            raise Interrupted("the player was torn down") from None
        if (reason := _interruption(player, event)) is not None:
            raise Interrupted(reason)


async def _revert(player: "Player", applied: dict[str, Any]) -> list[str]:
    """Put the values of `applied` back, the last first, whatever fails: the paths that could
    not be reverted, logged. It runs on cancellation too, inside an anyio cancel scope when
    the app called the trial, which cancels every await that suspends: it relies on
    `Player.set` setting at once, without suspending. The history does not record it."""
    failed: list[str] = []
    while applied:
        path, value = applied.popitem()
        try:
            await player.set(path, value, record=False)
        except Exception:
            logger.exception("perf.trial could not put %r back to %r", path, value)
            failed.append(path)
    return failed


async def run(
    player: "Player",
    worker: Executor,
    keys: Callable[["Player"], dict[str, str]],
    values: dict[str, JsonValue],
    seconds: float,
    settle: float,
    keep: bool,
) -> Trial:
    """Run a trial of `values` on `player`: see `Perf.trial`. The logs are read on `worker`,
    the subjects named by `keys`. The player's history records only the values it keeps, one
    change per path, with the origin of the caller's context."""
    if not values:
        raise CommandError("No values to try: `set` is empty")
    previous: dict[str, JsonValue] = {}
    for path in values:
        try:
            previous[path] = player.get(path)
        except MixTapeError as exc:
            raise CommandError(f"Cannot try {path!r}: it cannot be put back: {exc}") from exc
    loop = asyncio.get_running_loop()
    recorder = Recorder(interval=INTERVAL)
    stream = player.events()

    async def measure(length: float) -> Window:
        """The window of `length` seconds from now, after a window that drops the time since
        the last"""
        await loop.run_in_executor(worker, recorder.window, keys(player))
        await _wait(player, stream, length)
        return await loop.run_in_executor(worker, recorder.window, keys(player))

    applied: dict[str, Any] = {}  # path → the value to put back, in the order applied
    tried: dict[str, Any] = {}  # path → the value set, as the player reads it back
    try:
        before = await measure(seconds)
        for path, value in values.items():
            await player.set(path, value, record=False)
            applied[path] = previous[path]
            tried[path] = player.get(path)
        await _wait(player, stream, settle)
        during = await measure(seconds)
        after = None
        if not keep:
            if failed := await _revert(player, applied):
                raise CommandError(f"Could not put back {', '.join(map(repr, failed))}")
            await _wait(player, stream, settle)
            after = await measure(seconds)
        else:
            for path, value in tried.items():
                player._history.record_set(path, previous[path], value, origin.get())
    except Interrupted as exc:
        failed = await _revert(player, applied)
        lost = f"; {', '.join(map(repr, failed))} could not be put back" if failed else ""
        raise CommandError(f"The trial stopped, {exc}{lost}") from None
    except BaseException:  # a rejected value, a cancellation: not to leave the change behind
        await _revert(player, applied)
        raise
    finally:
        stream.close()
        recorder.finish({})
    return Trial(
        set=values,
        previous=previous,
        kept=keep,
        seconds=seconds,
        settle=settle,
        changes=_compare(before, during),
        drift=None if after is None else _compare(before, after),
        windows=Windows(before=before, during=during, after=after),
    )
