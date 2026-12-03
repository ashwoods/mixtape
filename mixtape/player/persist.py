"""Keeping a player's changes in a file, to make them again on its next start: after a crash
of the process, or a restart. What the file keeps is configuration, not what plays: the
applied changes of the history, the base the history no longer holds, and the names exposed."""

import asyncio
import contextlib
import fcntl
import logging
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from gi.repository import Gst
from pydantic import ValidationError

from .. import events
from ..exceptions import EditsError
from ..model import validation_reasons
from ..spec import ChangeSpec, EditsSpec

if TYPE_CHECKING:
    from . import Player

logger = logging.getLogger(__name__)

DELAY = 0.2
"""Seconds the changes gather before they are saved: a slider dragged is one write"""

RETRY = 0.05
"""Seconds between looks whether a waiting change can be tried: no other under way"""


class Edits:
    """The file a player keeps its changes in, which it alone writes while it has it."""

    def __init__(self, player: "Player", path: Path) -> None:
        self._player = player
        self.path = path
        self._lock: int | None = None  # the descriptor of `path.lock`, locked
        self._timer: asyncio.TimerHandle | None = None
        self._waiting: list[ChangeSpec] = []  # saved, not made yet: tried again once playing
        self._retry: asyncio.Task[None] | None = None
        self._trying = False  # the waiting ones are tried again: the file leaves them out
        self._dirty = False  # changed since the last save

    def open(self) -> EditsSpec | None:
        """Lock the file for this player and read what it saved, None for a new file."""
        lock = self.path.with_name(f"{self.path.name}.lock")
        try:
            fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)
        except OSError as exc:
            raise EditsError(f"Cannot keep the changes in {self.path}: {exc.strerror}") from exc
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            raise EditsError(f"Another player keeps its changes in {self.path}") from None
        except OSError as exc:  # a file system without locks
            os.close(fd)
            raise EditsError(f"Cannot lock {lock}: {exc.strerror}") from exc
        self._lock = fd
        try:
            return self._read()
        except BaseException:
            self.close(save=False)
            raise

    def _read(self) -> EditsSpec | None:
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except (OSError, UnicodeDecodeError) as exc:
            raise EditsError(f"Cannot read {self.path}: {exc}") from exc
        try:
            saved = EditsSpec.model_validate_json(text)
        except ValidationError as exc:
            reasons = validation_reasons(exc)
            raise EditsError(f"{self.path} is not a file of saved changes: {reasons}") from exc
        description = self._player.pipeline_description
        if saved.description != description:
            raise EditsError(
                f"{self.path} has the changes of another pipeline, {saved.description!r}, "
                f"not {description!r}",
                hint="delete it to start again, or keep these changes in another file",
            )
        return saved

    async def restore(self, saved: EditsSpec) -> list[dict[str, Any]]:
        """Make the saved changes again, in order, up to one that fails: it and those after
        it wait until the pipeline plays, and are tried again then. Returns `{label}` for each,
        with `error` for those that wait."""
        player, history = self._player, self._player._history
        player._model.expose_names(saved.exposed)
        changes = [*saved.base, *saved.changes]
        made = len(changes)
        error: str | None = None
        for i, change in enumerate(changes):
            try:
                await history._apply(change, undo=False)
            except Exception as exc:
                made, error = i, str(exc)
                break
        self._waiting = changes[made:]
        history.load(changes[: min(made, len(saved.base))], changes[len(saved.base) : made])
        report: list[dict[str, Any]] = [{"label": c.label} for c in changes[:made]]
        for change in self._waiting:
            reason = error if change is self._waiting[0] else f"after {self._waiting[0].label}"
            report.append({"label": change.label, "error": reason})
        if self._waiting:
            after = len(self._waiting) - 1
            logger.warning(
                "Could not make the saved change %s yet (%s): it waits for the pipeline to play%s",
                self._waiting[0].label,
                error,
                f", with {after} after it" if after else "",
            )
            stream = player.events()  # now: it may play before the task starts
            self._retry = asyncio.get_running_loop().create_task(self._when_playing(stream))
        return report

    async def _when_playing(self, stream: events.EventStream) -> None:
        """Make the waiting changes once the pipeline plays: a change to a pad or an element
        that the pipeline makes as it starts (a decodebin's) could not be made before. Those
        that fail again are dropped.

        A change is tried when the pipeline plays and no other is under way: it is not
        refused for the moment it comes at. The file leaves them out while they are tried, and
        keeps them while they wait: a change that crashes the process is not made again on
        the next start, and again."""
        try:
            async for event in stream:
                if (
                    isinstance(event, events.StateChanged)
                    and event.new == Gst.State.PLAYING
                    and event.pending == Gst.State.VOID_PENDING
                ):
                    break
            else:
                return  # torn down first: the file keeps them for the next start
        finally:
            stream.close()
        player, history = self._player, self._player._history
        while self._waiting:
            change = self._waiting[0]
            async with history._lock:  # no undo between the look and the change
                ready = player.state == Gst.State.PLAYING and player._editor.refusal() is None
                if self._trying != ready:  # out of the file only while tried
                    self._trying = ready
                    self.save()
                if ready:
                    try:
                        await history._apply(change, undo=False)
                    except Exception as exc:
                        for dropped in self._waiting:
                            why = exc if dropped is change else f"after {change.label}"
                            logger.warning("Dropped the saved change %s: %s", dropped.label, why)
                        self._waiting = []
                        self._trying = False
                        self.changed()
                        return
                    del self._waiting[0]
                    history.add(change)
                    self.save()  # at once: a crash at the next keeps this one
                    continue
            await asyncio.sleep(RETRY)
        self._trying = False

    def changed(self) -> None:
        """Save the changes in `DELAY`, with those that come until then."""
        self._dirty = True
        loop = self._player.loop
        if self._timer is None and loop is not None and not loop.is_closed():
            self._timer = loop.call_later(DELAY, self.save)

    def save(self) -> None:
        """Write the file at once: whole, to a file of its own, which then replaces it, so a
        crash meanwhile leaves the one before. A failure is logged."""
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        player, history = self._player, self._player._history
        spec = EditsSpec(
            description=player.pipeline_description,
            exposed=player._model.exposed_names,
            base=history.base or [],
            changes=[*history.applied(), *([] if self._trying else self._waiting)],
        )
        temporary = self.path.with_name(f"{self.path.name}.tmp")
        try:
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                os.fchmod(fd, 0o600)  # one that a crash left may have others
                file.write(spec.model_dump_json(indent=2) + "\n")
                file.flush()
                os.fsync(fd)
            os.replace(temporary, self.path)
        except OSError as exc:
            logger.error("Could not save the changes in %s: %s", self.path, exc)
            with contextlib.suppress(OSError):
                os.unlink(temporary)
            return
        self._dirty = False
        with contextlib.suppress(OSError):  # the rename itself survives a power cut
            directory = os.open(self.path.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)

    def close(self, *, save: bool = True) -> None:
        """Save what waits to be saved, and let another player have the file."""
        if self._retry is not None:
            if not self._retry.done() and not self._retry.get_loop().is_closed():
                self._retry.cancel()
            self._retry = None
            if self._trying:  # stopped before they were tried: the next start tries them
                self._trying, self._dirty = False, bool(self._waiting) or self._dirty
        if self._dirty and save:
            self.save()
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        if self._lock is not None:
            with contextlib.suppress(OSError):
                os.close(self._lock)
            self._lock = None
