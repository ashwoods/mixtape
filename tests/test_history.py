"""The player's history: property sets recorded, merged and capped, undone and redone, as plain
data."""

import asyncio
from typing import Any

import pytest

from mixtape import Player
from mixtape.events import HistoryChanged
from mixtape.exceptions import CommandError
from mixtape.player.history import LIMIT, origin
from mixtape.spec import HistorySpec, SetChangeSpec

QUEUE = "videotestsrc name=src ! queue name=q ! fakesink"
LIVE = (
    "videotestsrc is-live=true ! capsfilter name=f caps=video/x-raw,width=320 ! videoconvert "
    "! fakesink"
)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def clocked(player: Player) -> Clock:
    clock = Clock()
    player._history.clock = clock
    return clock


def sets(player: Player) -> list[tuple[str, Any, Any, str | None]]:
    changes = player.history.changes
    assert all(isinstance(c, SetChangeSpec) for c in changes)
    return [(c.path, c.old, c.new, c.origin) for c in changes if isinstance(c, SetChangeSpec)]


@pytest.mark.asyncio
async def test_sets_are_recorded_and_merge_within_two_seconds(Gst: Any) -> None:
    async with Player.from_description(QUEUE) as player:
        clock = clocked(player)
        await player.set("q.max-size-buffers", 7)
        (change,) = player.history.changes
        assert change == SetChangeSpec(
            label="set q.max-size-buffers", path="q.max-size-buffers", old=200, new=7
        )
        assert player.history.position == 1

        clock.now += 1.5
        await player.set("q.max-size-buffers", 8)
        clock.now += 1.5  # 3 s after the first, 1.5 s after the one before: still a drag
        await player.set("q.max-size-buffers", 9)
        assert sets(player) == [("q.max-size-buffers", 200, 9, None)]

        clock.now += 2.5
        await player.set("q.max-size-buffers", 10)
        await player.set("src.pattern", "ball")  # another path
        await player.set("src.pattern", "ball")  # changes nothing: not recorded
        token = origin.set("assistant")
        try:
            await player.set("src.pattern", "snow")  # another origin
        finally:
            origin.reset(token)
        await player.set("src.pattern", "smpte", record=False)
        assert sets(player) == [
            ("q.max-size-buffers", 200, 9, None),
            ("q.max-size-buffers", 9, 10, None),
            ("src.pattern", "smpte", "ball", None),
            ("src.pattern", "ball", "snow", "assistant"),
        ]

        clock.now += 5
        await player.set("q.max-size-buffers", 11)
        clock.now += 1
        await player.set("q.max-size-buffers", 10)  # back where it was: no change at all
        assert len(player.history.changes) == 4 and player.history.position == 4
        clock.now += 1
        await player.set("q.max-size-buffers", 12)  # merges no more into the one before
        assert sets(player)[-1] == ("q.max-size-buffers", 10, 12, None)


@pytest.mark.asyncio
async def test_a_new_change_drops_the_undone_ones_and_the_oldest_go_past_the_limit(
    Gst: Any,
) -> None:
    async with Player.from_description(QUEUE) as player:
        clock = clocked(player)
        for value in range(1, 4):
            await player.set("q.max-size-buffers", value)
            clock.now += 3
        await player.undo()
        await player.undo()
        assert player.history.position == 1 and len(player.history.changes) == 3
        await player.set("q.max-size-buffers", 50)
        assert sets(player) == [
            ("q.max-size-buffers", 200, 1, None),
            ("q.max-size-buffers", 1, 50, None),
        ]

        for value in range(100, 100 + LIMIT + 3):
            clock.now += 3
            await player.set("q.max-size-buffers", value)
        history = player.history
        assert len(history.changes) == LIMIT == history.position
        first, last = history.changes[0], history.changes[-1]
        assert isinstance(first, SetChangeSpec) and isinstance(last, SetChangeSpec)
        assert first.old == 100 + 2 and last.new == 100 + LIMIT + 2


@pytest.mark.asyncio
async def test_undo_and_redo_on_a_playing_pipeline(Gst: Any) -> None:
    async with Player.from_description(LIVE) as player:
        await player.play()
        assert player.unavailable()["undo"] == "Nothing to undo"
        assert player.unavailable()["redo"] == "Nothing to redo"
        with pytest.raises(CommandError, match="Nothing to undo"):
            await player.invoke("undo")

        await player.set("f.caps", "video/x-raw,width=160")
        assert sets(player) == [
            ("f.caps", "video/x-raw, width=(int)320", "video/x-raw, width=(int)160", None)
        ]
        assert "undo" not in player.unavailable()
        assert await player.invoke("undo") == "set f.caps"
        assert player.get("f.caps") == "video/x-raw, width=(int)320"
        assert player.history.position == 0 and len(player.history.changes) == 1
        assert player.unavailable().get("undo") == "Nothing to undo"
        assert "redo" not in player.unavailable()

        assert await player.invoke("redo") == "set f.caps"
        assert player.get("f.caps") == "video/x-raw, width=(int)160"
        assert player.history.position == 1
        assert player.unavailable().get("redo") == "Nothing to redo"
        assert "undo" not in player.unavailable()
        assert player.get("state") == "playing" and player.error is None

        # a change that no longer applies: the element is gone
        player._history.add(SetChangeSpec(label="set gone.x", path="gone.x", old=1, new=2))
        before = player.history
        with pytest.raises(CommandError, match=r"^Could not undo set gone.x: Unknown "):
            await player.invoke("undo")
        assert player.history == before


def test_undo_and_redo_have_their_label_as_result(Gst: Any) -> None:
    spec = Player.from_description(QUEUE).describe()
    assert spec.commands["undo"].result == {"type": "string"}
    assert spec.commands["redo"].builtin and spec.commands["redo"].result == {"type": "string"}
    assert spec.commands["play"].result is None  # a Gst.StateChangeReturn is no one's business


@pytest.mark.asyncio
async def test_every_change_of_the_history_is_published(Gst: Any) -> None:
    async with Player.from_description(QUEUE) as player:
        stream = player.events()
        await player.set("q.max-size-buffers", 7)
        await player.undo()
        await player.redo()
        await player.set("q.max-size-buffers", 7)  # changes nothing: no event
        await asyncio.sleep(0)
        stream.close()
        seen = [e.history async for e in stream if isinstance(e, HistoryChanged)]
        assert [h.position for h in seen] == [1, 0, 1]
        assert seen[-1] == player.history


def test_the_history_is_plain_data() -> None:
    history = HistorySpec(
        changes=[
            SetChangeSpec(label="set f.caps", path="f.caps", old=None, new="video/x-raw"),
            SetChangeSpec(label="set v.volume", path="v.volume", old=1.0, new=0.5),
            SetChangeSpec(label="set a.flags", path="a.flags", old=[], new=["x", "y"], origin="me"),
            SetChangeSpec(label="set q.n", path="q.n", old=200, new=7, origin="assistant"),
        ],
        position=3,
    )
    assert HistorySpec.model_validate(history.model_dump(mode="json")) == history
    assert history.model_dump(mode="json")["changes"][0]["kind"] == "set"
