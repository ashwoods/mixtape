"""`perf.trial`, in processes of their own: tracers exist only when GStreamer initialises with
them, and a trial measures a live pipeline."""

import json
import subprocess
import sys
import textwrap
from typing import Any

import pytest

from tests.test_perf import run_env

PRELUDE = textwrap.dedent("""
    import asyncio, json
    from mixtape import Player
    from mixtape.exceptions import CommandError

    PATH = "q.max-size-buffers"  # 200 by default

    async def main():
        player = Player.from_description(
            "videotestsrc is-live=true ! video/x-raw,width=64,height=48 ! queue name=q "
            "! fakesink sync=true",
            features=["perf"],
            expose_all=True,
        )
        out = {}

        def trial(**args):
            return player.invoke("perf.trial", **{"seconds": 0.4, "settle": 0.1, **args})

        async def changed():
            while player.get(PATH) == 200:
                await asyncio.sleep(0.01)
            await asyncio.sleep(0.1)  # into the phase `during`

        async with player:
            await player.play()
""")
POSTLUDE = """
        print(json.dumps(out))

asyncio.run(main())
"""


def run(body: str) -> dict[str, Any]:
    """The `out` of `body`, which runs in `main` of `PRELUDE` (indented as that is)."""
    script = PRELUDE + textwrap.indent(textwrap.dedent(body), " " * 8) + POSTLUDE
    done = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        timeout=30,
        env=run_env(),
    )
    assert done.returncode == 0, done.stderr
    result: dict[str, Any] = json.loads(done.stdout.splitlines()[-1])
    return result


def test_a_trial_measures_before_during_and_after_and_reverts() -> None:
    out = run("""
        task = asyncio.create_task(trial(set={PATH: 7}))
        await changed()
        out["during"] = player.get(PATH)
        out["trial"] = (await task).model_dump(mode="json")
        out["after"] = player.get(PATH)
        out["history"] = player.history.model_dump(mode="json")
    """)
    assert (out["during"], out["after"]) == (7, 200)
    assert out["history"] == {"changes": [], "position": 0}  # a trial is no change
    trial = out["trial"]
    assert trial["set"] == {"q.max-size-buffers": 7}
    assert trial["previous"] == {"q.max-size-buffers": 200}
    assert (trial["kept"], trial["seconds"], trial["settle"]) == (False, 0.4, 0.1)
    for phase in ("before", "during", "after"):
        window = trial["windows"][phase]
        assert 0.3e9 < window["end"] - window["start"] < 0.9e9, phase
        assert window["metrics"]["element.latency"]["q"]["n"] >= 1, phase
        assert window["metrics"]["pad.buffers"]["q:src"]["last"] > 0, phase  # its own rates
    assert trial["changes"]["compared"] > 0 and trial["drift"]["compared"] > 0
    for comparison in (trial["changes"], trial["drift"]):
        assert {"regressions", "improvements", "compared"} == comparison.keys()
    assert list(trial)[-3:] == ["changes", "drift", "windows"]  # what a cut JSON still shows


def test_a_kept_trial_leaves_the_change_and_has_no_after() -> None:
    out = run("""
        result = await trial(set={PATH: 7}, keep=True)
        out["trial"] = result.model_dump(mode="json")
        out["value"] = player.get(PATH)
        out["changes"] = player.history.model_dump(mode="json")["changes"]
        out["undone"] = await player.undo()
        out["undo"] = player.get(PATH)
    """)
    assert out["value"] == 7
    assert out["changes"] == [
        {
            "kind": "set",
            "label": "set q.max-size-buffers",
            "origin": None,
            "path": "q.max-size-buffers",
            "old": 200,
            "new": 7,
        }
    ]
    assert (out["undone"], out["undo"]) == ("set q.max-size-buffers", 200)
    trial = out["trial"]
    assert trial["kept"] is True and trial["drift"] is None
    assert trial["windows"]["after"] is None
    assert trial["windows"]["during"]["metrics"] and trial["changes"]["compared"] > 0


@pytest.mark.parametrize(
    ("action", "reason"),
    [
        ("player.stop()", "not PLAYING"),  # PAUSED or NULL: it goes through PAUSED
        ("player.pause()", "PAUSED"),
        ("player.eos()", "end of the stream"),
    ],
)
def test_a_trial_stops_and_reverts_when_the_pipeline_stops_playing(
    action: str, reason: str
) -> None:
    out = run(f"""
        task = asyncio.create_task(trial(set={{PATH: 7}}))
        await changed()
        out["during"] = player.get(PATH)
        await {action}
        try:
            await task
        except CommandError as exc:
            out["error"] = str(exc)
        out["after"] = player.get(PATH)
    """)
    assert (out["during"], out["after"]) == (7, 200)
    assert out["error"].startswith("The trial stopped, ") and reason in out["error"]


def test_a_cancelled_trial_reverts() -> None:
    out = run("""
        task = asyncio.create_task(trial(set={PATH: 7}))
        await changed()
        out["during"] = player.get(PATH)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            out["cancelled"] = True
        out["after"] = player.get(PATH)
        out["again"] = (await trial(set={PATH: 7}, seconds=0.1, settle=0)).kept  # not stuck
    """)
    assert (out["during"], out["after"], out["cancelled"], out["again"]) == (7, 200, True, False)


def test_the_assistant_owns_a_kept_trial_and_its_stop_reverts_a_running_one() -> None:
    """Through the assistant's `api` tool, which calls the app in process: a cancellation
    reaches the trial through the app's middleware."""
    out = run("""
        from mixtape.interfaces.assistant.api import ORIGIN, Api
        from mixtape.interfaces.http import create_app

        app = create_app(player)
        api = Api(lambda: app)
        call = "/api/commands/perf.trial"
        body = {"seconds": 0.2, "settle": 0}

        await api.call("POST", call, {**body, "set": {PATH: 7}, "keep": True})
        origins = [c.origin for c in player.history.changes]
        out["kept"] = (player.get(PATH), origins)
        out["undone"] = await player.revert(ORIGIN)
        out["after_undo"] = player.get(PATH)

        task = asyncio.create_task(api.call("POST", call, {**body, "set": {PATH: 9}}))
        await changed()
        out["during"] = player.get(PATH)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            out["cancelled"] = True
        out["after"] = player.get(PATH)
    """)
    assert out["kept"] == [7, ["assistant"]]
    assert out["undone"] == [{"label": "set q.max-size-buffers"}]
    assert out["after_undo"] == 200
    assert (out["during"], out["cancelled"], out["after"]) == (9, True, 200)


def test_a_trial_is_refused_or_fails_before_anything_changes() -> None:
    out = run("""
        async def failure(**args):
            try:
                await trial(**args)
            except CommandError as exc:
                return str(exc)

        out["empty"] = await failure(set={})
        out["unknown"] = await failure(set={PATH: 7, "q.nope": 1})
        out["value"] = player.get(PATH)
        try:  # rejected after the first is set: that one is put back
            await trial(set={PATH: 7, "q.max-size-time": "long"}, seconds=0.1, settle=0)
        except Exception as exc:
            out["rejected"] = type(exc).__name__
        out["value_after_rejected"] = player.get(PATH)

        first = asyncio.create_task(trial(set={PATH: 7}, seconds=0.2, settle=0))
        await changed()
        out["second"] = await failure(set={PATH: 9})
        out["first"] = (await first).kept
        out["unavailable"] = player.unavailable().get("perf.trial")

        await player.pause()
        out["paused"] = await failure(set={PATH: 7})
        out["after"] = player.get(PATH)
    """)
    assert "No values to try" in out["empty"]
    assert "q.nope" in out["unknown"] and out["value"] == 200
    assert out["rejected"] == "InvalidValueError" and out["value_after_rejected"] == 200
    assert "already running" in out["second"] and out["first"] is False
    assert out["unavailable"] is None
    assert "not playing" in out["paused"] and out["after"] == 200
