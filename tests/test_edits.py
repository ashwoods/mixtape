"""Keeping the changes in a file with `persist` and `mixtape run --edits`, and making them again
on the next start: after a teardown, and after the process was killed."""

import asyncio
import gc
import json
import logging
import os
import signal
import stat
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from mixtape import Player
from mixtape.cli import main
from mixtape.exceptions import EditsError
from mixtape.player.persist import DELAY
from mixtape.spec import ChangeSpec, EditsSpec, SetChangeSpec

TEE = (
    "audiotestsrc name=src is-live=true ! tee name=t ! queue name=q ! volume name=vol "
    "! fakesink name=sink"
)


def topology(player: Player) -> tuple[set[str], set[tuple[str, str]]]:
    graph = player.graph()
    return set(graph.nodes), {(link.source, link.sink) for link in graph.links}


def saved(path: Path) -> EditsSpec:
    return EditsSpec.model_validate_json(path.read_text())


@pytest.mark.asyncio
async def test_the_changes_come_back_in_a_new_player(Gst: Any, tmp_path: Path) -> None:
    path = tmp_path / "edits.json"
    first = Player.from_description(TEE)
    async with first:
        assert await first.persist(path) == []
        await first.insert("audioamplify name=amp", after="vol")
        await first.set("amp.amplification", 2.0)
        await first.replace("q", by="queue name=q2")
        await first.branch("t", "queue name=bq ! fakesink name=bsink")
        await first.prune("bq")
        await first.remove("amp")
        await first.undo()  # undone: not saved
        applied = first.history.changes[: first.history.position]
        shape = topology(first)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert saved(path).changes == applied

    second = Player.from_description(TEE)
    async with second:
        report = await second.persist(path)
        assert report == [{"label": change.label} for change in applied]
        assert topology(second) == shape
        assert second.get("amp.amplification") == 2.0
        assert second.history.changes == applied
        assert second.history.position == len(applied)
        assert await second.undo() == "prune bq"  # the changes it made again can be undone
        assert "bsink" in second.graph().nodes


@pytest.mark.asyncio
async def test_changes_past_the_limit_are_kept_in_the_base(
    Gst: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("mixtape.player.history.LIMIT", 2)
    path = tmp_path / "edits.json"
    first = Player.from_description(TEE)
    async with first:
        await first.persist(path)
        await first.set("vol.volume", 0.5)
        await first.set("vol.mute", True)
        await first.set("vol.volume", 0.25)  # replaces 0.5 in the base
        await first.insert("audioamplify name=amp", after="vol")
        await first.set("amp.amplification", 3.0)
        await first.set("vol.mute", False)
    file = saved(path)
    base = ["set vol.mute", "set vol.volume", "insert amp after vol"]
    assert [c.label for c in file.base] == base
    assert [c.label for c in file.changes] == ["set amp.amplification", "set vol.mute"]

    second = Player.from_description(TEE)
    async with second:
        await second.persist(path)
        assert (second.get("vol.volume"), second.get("vol.mute")) == (0.25, False)
        assert second.get("amp.amplification") == 3.0
        assert len(second.history.changes) == 2
    assert saved(path) == file


def test_another_description_is_refused(
    Gst: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "edits.json"
    assert main(["run", "--edits", str(path), "audiotestsrc num-buffers=1 ! fakesink"]) == 0
    before = path.read_text()
    assert main(["run", "--edits", str(path), "audiotestsrc num-buffers=2 ! fakesink"]) == 2
    err = capsys.readouterr().err
    assert "has the changes of another pipeline, 'audiotestsrc num-buffers=1 ! fakesink'" in err
    assert path.read_text() == before


@pytest.mark.asyncio
async def test_a_change_that_fails_waits_until_the_pipeline_plays(
    Gst: Any, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """The decodebin makes its wavparse as it starts: a set of it waits until then. A change
    that fails then too is dropped, with those after it."""
    path = tmp_path / "edits.json"
    never = SetChangeSpec(label="set nope.x", path="nope.x", old=0, new=1)
    after = SetChangeSpec(label="set sink.sync", path="sink.sync", old=False, new=True)
    later = waiting(Gst, path, never, after)
    player = Player.from_description(DECODED)
    async with player:
        report = await player.persist(path)
        assert [r.get("error", "") for r in report][1:] == [f"after {later.label}"] * 2
        assert f"'{later.path}'" in report[0]["error"]
        assert player.history.changes == []
        assert saved(path).changes == [later, never, after]  # until they are tried again
        with caplog.at_level(logging.WARNING, "mixtape"):
            await player.play()
            await bounded(until(lambda: "set sink.sync" in caplog.text))
            await asyncio.sleep(DELAY * 2)  # saved
        assert player.get(later.path) is True
        assert player.get("sink.sync") is False
        assert player.history.changes == [later]
    assert saved(path).changes == [later]
    assert "Dropped the saved change set nope.x" in caplog.text
    assert "Dropped the saved change set sink.sync: after set nope.x" in caplog.text


DECODED = (
    "audiotestsrc name=src is-live=true ! volume name=vol ! wavenc name=enc ! decodebin "
    "! fakesink name=sink"
)


def bounded(awaitable: Any) -> Any:
    return asyncio.wait_for(awaitable, 5)


async def until(condition: Callable[[], bool]) -> None:
    while not condition():
        await asyncio.sleep(0.01)


def waiting(Gst: Any, path: Path, *changes: ChangeSpec) -> SetChangeSpec:
    """Save `changes` for `DECODED`, after a set of the wavparse its decodebin makes as it
    starts, so they all wait for it to play. Returns that set."""
    probe = Gst.ElementFactory.make("wavparse")  # the names count up in the process
    name = f"wavparse{int(probe.get_name().removeprefix('wavparse')) + 1}"
    later = SetChangeSpec(
        label=f"set {name}.ignore-length", path=f"{name}.ignore-length", old=False, new=True
    )
    spec = EditsSpec(description=DECODED, exposed=[name], changes=[later, *changes])
    path.write_text(spec.model_dump_json())
    return later


@pytest.mark.asyncio
async def test_a_waiting_change_waits_for_another_under_way(
    Gst: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An edit under way when the pipeline starts to play refuses another for the moment: the
    waiting ones wait for it to end, and are not dropped. The file keeps them while they wait,
    and leaves them out while they are tried, so that one that crashes the process is not
    made again on every start."""
    path = tmp_path / "edits.json"
    async with Player.from_description(DECODED) as other:
        await other.insert("audioamplify name=amp", after="vol")
        [insert] = other.history.changes
    later = waiting(Gst, path, insert)
    player = Player.from_description(DECODED)
    async with player:
        await player.persist(path)
        history, filed = player._history, []
        apply = history._apply

        async def trying(change: ChangeSpec, *, undo: bool) -> None:
            filed.append(saved(path).changes)
            await apply(change, undo=undo)

        monkeypatch.setattr(history, "_apply", trying)
        async with player._editor._lock:  # another edit, under way
            await player.play()
            await asyncio.sleep(DELAY * 2)
            assert saved(path).changes == [later, insert]
        await bounded(until(lambda: player.history.changes == [later, insert]))
        assert "amp" in player.graph().nodes
        assert filed == [[], [later]]
    assert saved(path).changes == [later, insert]


@pytest.mark.filterwarnings("ignore::pytest.PytestUnraisableExceptionWarning")  # the task left
def test_a_loop_closed_while_changes_wait(Gst: Any, tmp_path: Path) -> None:
    """A loop closed with the retry waiting on it: the player is used again, and the file
    keeps the waiting changes."""
    path = tmp_path / "edits.json"
    later = waiting(Gst, path)
    player = Player.from_description(DECODED)
    loop = asyncio.new_event_loop()
    loop.run_until_complete(player.persist(path))
    loop.close()
    asyncio.run(player.ready())  # used to raise "Event loop is closed"
    player.teardown()
    gc.collect()  # the task left on the loop goes here, and its warning with it
    assert saved(path).changes == [later]


@pytest.mark.asyncio
async def test_one_player_keeps_a_file_and_from_the_start(Gst: Any, tmp_path: Path) -> None:
    path = tmp_path / "edits.json"
    first, second = Player.from_description(TEE), Player.from_description(TEE)
    async with first, second:
        await first.persist(path)
        with pytest.raises(EditsError, match="Another player keeps its changes in"):
            await second.persist(path)
        with pytest.raises(EditsError, match="already"):
            await first.persist(path)
        await second.set("vol.volume", 0.5)
        with pytest.raises(EditsError, match="from the start"):
            await second.persist(tmp_path / "other.json")
    third = Player.from_description(TEE)
    async with third:
        await third.persist(path)  # the first let it go


def test_the_changes_come_back_after_the_process_is_killed(tmp_path: Path) -> None:
    """The core of it: `mixtape run --edits` killed with no chance to clean up, as a crash of
    a plugin kills it, and started again with the same command."""
    path = tmp_path / "edits.json"
    command = [
        *(sys.executable, "-m", "mixtape", "run", "--http", "0", "--json"),
        *("--edits", str(path), TEE),
    ]

    def call(url: str, name: str, args: dict[str, Any] | None = None) -> Any:
        request = urllib.request.Request(
            f"{url}/api/commands/{name}", data=json.dumps(args or {}).encode(), method="POST"
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.load(response)["result"]

    def history(url: str) -> Any:
        with urllib.request.urlopen(f"{url}/api/history", timeout=10) as response:
            return json.load(response)

    def start() -> tuple[subprocess.Popen[str], str]:
        process = subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
        )
        assert process.stdout is not None
        line = process.stdout.readline()
        assert line, process.communicate(timeout=10)
        return process, json.loads(line)["url"]

    process, url = start()
    try:
        assert call(url, "insert", {"element": "audioamplify name=amp", "after": "vol"}) == ["amp"]
        call(url, "branch", {"tee": "t", "element": "queue name=bq ! fakesink name=bsink"})
        request = urllib.request.Request(
            f"{url}/api/elements/amp", data=b'{"amplification": 3}', method="PATCH"
        )
        urllib.request.urlopen(request, timeout=10).close()
        before = history(url)
        for _ in range(100):  # saved a moment after the last change
            if path.exists() and len(saved(path).changes) == 3:
                break
            time.sleep(0.05)
        os.kill(process.pid, signal.SIGKILL)
        process.wait(timeout=10)
    finally:
        process.kill()
        process.communicate()
    assert len(before["changes"]) == 3

    process, url = start()
    try:
        assert history(url) == before
    finally:
        process.send_signal(signal.SIGINT)
        _, err = process.communicate(timeout=20)
    assert "Made 3 saved changes again" not in err  # --json: no notices
