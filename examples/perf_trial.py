"""Try a change on the playing pipeline with `perf.trial`, from Python.

python3 examples/perf_trial.py
"""

# --8<-- [start:trial]
import asyncio

from mixtape import Player

DESCRIPTION = "videotestsrc is-live=true ! queue name=q ! identity name=work ! fakesink"


async def main() -> None:
    async with Player.from_description(DESCRIPTION, features=["perf"]) as player:
        await player.play()
        trial = await player.invoke(
            "perf.trial", set={"work.sleep-time": 15000}, seconds=1, settle=0.2
        )
        print("tried", trial.set, "over", trial.previous)
        # > tried {'work.sleep-time': 15000} over {'work.sleep-time': 0}
        print(
            "phases:",
            [p for p in ("before", "during", "after") if getattr(trial.windows, p) is not None],
        )
        # > phases: ['before', 'during', 'after']

        slower = {c.subject for c in trial.changes.regressions if c.metric == "element.latency"}
        print("work got slower:", "work" in slower)
        # > work got slower: True
        print("put back:", player.get("work.sleep-time"))
        # > put back: 0


if __name__ == "__main__":
    asyncio.run(main())
# --8<-- [end:trial]
