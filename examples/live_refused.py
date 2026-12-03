"""A change that is refused leaves the pipeline and its history as they were.

python3 examples/live_refused.py
"""

# --8<-- [start:refused]
import asyncio

from mixtape import Player
from mixtape.exceptions import MixTapeError

DESCRIPTION = "audiotestsrc name=src is-live=true ! volume name=vol ! fakesink name=sink"


async def attempt(player: Player, element: str, after: str) -> None:
    try:
        await player.insert(element, after=after)
    except MixTapeError as exc:
        print(f"{type(exc).__name__}: {exc}")


async def main() -> None:
    async with Player.from_description(DESCRIPTION) as player:
        await player.play()
        await attempt(player, "volume name=vol", after="src")
        # > CommandError: The pipeline has an element named 'vol' already
        await attempt(player, "audioamplify", after="nosuch")
        # > UnknownNameError: Unknown element 'nosuch'
        await attempt(player, "audioamplify ! fakesink", after="src")
        # > InvalidValueError: 'audioamplify ! fakesink' is not a chain of elements that has one input and one output

        await player.pause()
        await attempt(player, "audioamplify", after="src")
        # > CommandError: Change the pipeline while it plays or is stopped, not while it is paused
        print(len(player.history.changes), "changes")
        # > 0 changes


if __name__ == "__main__":
    asyncio.run(main())
# --8<-- [end:refused]
