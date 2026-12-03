"""A player's history: one timeline of the changes made to it, which `undo` and `redo` step
through. Its entries are plain data (`mixtape.spec`), with no GObject in them."""

import asyncio
import contextvars
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from .. import events
from ..exceptions import CommandError
from ..spec import (
    BranchChangeSpec,
    ChangeSpec,
    HistorySpec,
    PruneChangeSpec,
    ReplaceChangeSpec,
    SetChangeSpec,
)

if TYPE_CHECKING:
    from . import Player

origin: contextvars.ContextVar[str | None] = contextvars.ContextVar("mixtape_origin", default=None)
"""Who makes the changes in the current context, recorded with each: None unless a caller sets
it, as the assistant sets `"assistant"` around its calls of the API. Tasks started in the
context, such as an app's request handling, inherit it."""

MERGE_SECONDS = 2.0
"""A set of the same path and origin as the last change, within this many seconds of the set
before it, merges into that change: a slider dragged is one change"""
LIMIT = 100
"""The most changes the history keeps; the oldest go first"""
KEPT = "kept: changed since by someone else"
"""Why `revert` leaves a change applied that a later change of another origin builds on"""


def _elements(change: ChangeSpec) -> set[str]:
    """The names of the elements a change puts in or takes out, none for a set."""
    match change:
        case SetChangeSpec():
            return set()
        case ReplaceChangeSpec():
            return {e.name for e in (*change.elements, *change.by)}
        case _:
            return {e.name for e in change.elements}


def _named(change: ChangeSpec) -> set[str]:
    """The names of the elements a change names: the one of its path for a set, else the ones
    it puts in or takes out and the ones it links them to."""
    if isinstance(change, SetChangeSpec):
        key = change.path.rpartition(".")[0]
        return {key.rpartition(".")[2]} if key else set()
    if isinstance(change, BranchChangeSpec | PruneChangeSpec):
        pads = [change.tee]
    else:
        pads = [change.upstream, change.downstream]
    return _elements(change) | {p.element for p in pads if p.element is not None}


def _builds_on(later: ChangeSpec, change: ChangeSpec) -> bool:
    """Whether `later` changes what `change` did: it sets the same path, or names an element
    that `change` set a property of, put in or took out."""
    if isinstance(change, SetChangeSpec):
        if isinstance(later, SetChangeSpec) and later.path == change.path:
            return True
        return bool(_named(change) & _named(later))
    return bool(_elements(change) & _named(later))


class History:
    """The changes of a player, oldest first: `changes[:position]` are applied, the rest were
    undone and can be redone. Every change of it publishes a `HistoryChanged`."""

    def __init__(self, player: "Player") -> None:
        self._player = player
        self._changes: list[ChangeSpec] = []
        self._position = 0
        self._merge_until: float | None = None  # when the last change stops taking merges
        self._lock = asyncio.Lock()  # one undo, redo or revert at a time; sets go on meanwhile
        self.clock: Callable[[], float] = time.monotonic
        """The seconds the merging counts: a test may replace it"""
        self.base: list[ChangeSpec] | None = None
        """The applied changes that went past `LIMIT`, oldest first, when kept: a player that
        `persist`s its changes makes them again from these and the applied ones"""

    def spec(self) -> HistorySpec:
        return HistorySpec(changes=list(self._changes), position=self._position)

    def applied(self) -> list[ChangeSpec]:
        return self._changes[: self._position]

    def load(self, base: list[ChangeSpec], changes: list[ChangeSpec]) -> None:
        """Take `base` and `changes` as applied, as `persist` made them again."""
        self.base = list(base)
        over = max(len(changes) - LIMIT, 0)
        self._past_limit(changes[:over])
        self._changes = list(changes[over:])
        self._position = len(self._changes)
        self._merge_until = None
        self._changed()

    def _past_limit(self, changes: list[ChangeSpec]) -> None:
        """Keep the applied `changes` that go past `LIMIT` in the base, when it is kept: a set
        replaces the base's last of the same path when no change of the topology since names
        its element."""
        if self.base is None:
            return
        for change in changes:
            if isinstance(change, SetChangeSpec):
                for i in range(len(self.base) - 1, -1, -1):
                    earlier = self.base[i]
                    if isinstance(earlier, SetChangeSpec) and earlier.path == change.path:
                        del self.base[i]
                        break
                    if not isinstance(earlier, SetChangeSpec) and _named(earlier) & _named(change):
                        break
            self.base.append(change)

    def record_set(self, path: str, old: Any, new: Any, who: str | None) -> None:
        """Record that `path` went from `old` to `new`, set by `who`. A set that changed nothing
        is not recorded, and one that merges back to the value before is dropped."""
        now = self.clock()
        last = self._changes[-1] if self._changes else None
        if (
            self._merge_until is not None
            and now <= self._merge_until
            and self._position == len(self._changes)
            and isinstance(last, SetChangeSpec)
            and (last.path, last.origin) == (path, who)
        ):
            self._merge_until = now + MERGE_SECONDS
            if new == last.new:
                return
            if new == last.old:
                del self._changes[-1]
                self._position -= 1
                self._merge_until = None
            else:
                self._changes[-1] = last.model_copy(update={"new": new})
            self._changed()
            return
        if old == new:
            return
        self.add(SetChangeSpec(label=f"set {path}", origin=who, path=path, old=old, new=new))
        self._merge_until = now + MERGE_SECONDS

    def add(self, change: ChangeSpec) -> None:
        """Append an applied change, which drops the undone ones, and the oldest past `LIMIT`."""
        del self._changes[self._position :]
        self._changes.append(change)
        self._past_limit(self._changes[:-LIMIT])
        del self._changes[:-LIMIT]
        self._position = len(self._changes)
        self._merge_until = None
        self._changed()

    def undo_refusal(self) -> str | None:
        if not self._position:
            return "Nothing to undo"
        return self._refusal(self._changes[self._position - 1])

    def redo_refusal(self) -> str | None:
        if self._position == len(self._changes):
            return "Nothing to redo"
        return self._refusal(self._changes[self._position])

    def _refusal(self, change: ChangeSpec) -> str | None:
        """Why `change` cannot be applied now, or undone: a change to the topology waits as
        a new one does."""
        return None if isinstance(change, SetChangeSpec) else self._player._editor.refusal()

    async def undo(self) -> str:
        """Apply the inverse of the last applied change, unrecorded, and return its label.
        Raises `CommandError` when there is none or it fails, and then changes nothing."""
        async with self._lock:
            if (refusal := self.undo_refusal()) is not None:
                raise CommandError(refusal)
            change = self._changes[self._position - 1]
            self._merge_until = None  # no set merges into it meanwhile
            try:
                await self._apply(change, undo=True)
            except Exception as exc:
                raise CommandError(f"Could not undo {change.label}: {exc}") from exc
            self._place(change, applied=False)
            return change.label

    async def redo(self) -> str:
        """Apply the first undone change again, unrecorded, and return its label. Raises
        `CommandError` when there is none or it fails, and then changes nothing."""
        async with self._lock:
            if (refusal := self.redo_refusal()) is not None:
                raise CommandError(refusal)
            change = self._changes[self._position]
            self._merge_until = None
            try:
                await self._apply(change, undo=False)
            except Exception as exc:
                raise CommandError(f"Could not redo {change.label}: {exc}") from exc
            self._place(change, applied=True)
            return change.label

    def _place(self, change: ChangeSpec, *, applied: bool) -> None:
        """Put `change`, just undone or redone, at the end of the applied changes as they are
        now, or first of the undone ones: changes recorded meanwhile stay applied, before it."""
        index = next((i for i, c in enumerate(self._changes) if c is change), None)
        if index is not None:
            del self._changes[index]
            if index < self._position:
                self._position -= 1
        self._changes.insert(self._position, change)
        if applied:
            self._position += 1
        if (over := len(self._changes) - LIMIT) > 0:
            self._past_limit(self._changes[: min(over, self._position)])
            del self._changes[:over]
            self._position = max(self._position - over, 0)
        self._merge_until = None
        self._changed()

    async def revert(self, who: str) -> list[dict[str, Any]]:
        """Undo every applied change of `who`, the last first, and remove them from the
        history, with the undone ones. A change that cannot be undone stays, as it is still
        applied, and so does one that a later change of another origin names an element of
        (`KEPT`). Returns `{label}` for each, with `error` for those that stay."""
        async with self._lock:
            applied = self._changes[: self._position]
            mine = [c for c in applied if c.origin == who]
            if not mine:
                return []
            reverted: list[dict[str, Any]] = []
            gone: list[ChangeSpec] = []
            self._merge_until = None
            for change in reversed(mine):
                entry: dict[str, Any] = {"label": change.label}
                now = self._changes[: self._position]  # with what was recorded meanwhile
                at = next((i for i, c in enumerate(now) if c is change), len(now))
                later = now[at + 1 :]
                if any(c.origin != who and _builds_on(c, change) for c in later):
                    entry["error"] = KEPT
                else:
                    try:
                        await self._apply(change, undo=True)
                    except Exception as exc:
                        entry["error"] = str(exc)
                    else:
                        gone.append(change)
                reverted.append(entry)
            self._changes = [
                c for c in self._changes[: self._position] if not any(c is g for g in gone)
            ]
            self._position = len(self._changes)
            self._merge_until = None
            self._changed()
            return reverted

    async def _apply(self, change: ChangeSpec, *, undo: bool) -> None:
        """Apply `change`, or its inverse, without recording it."""
        match change:
            case SetChangeSpec(path=path, old=old, new=new):
                await self._player.set(path, old if undo else new, record=False)
            case _:
                await self._player._editor.apply(change, undo=undo)

    def _changed(self) -> None:
        self._player._publish(events.HistoryChanged(self.spec()))
        if (edits := self._player._persisted) is not None:
            edits.changed()
