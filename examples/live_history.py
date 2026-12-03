"""The history: sets that merge, sets that are not recorded, the limit, and the changes of one
origin reverted.

python3 examples/live_history.py
"""

# --8<-- [start:history]
import asyncio

from mixtape import Player
from mixtape.player.history import origin

DESCRIPTION = "audiotestsrc name=src is-live=true ! volume name=vol ! fakesink name=sink"


async def main() -> None:
    async with Player.from_description(DESCRIPTION) as player:
        await player.play()
        for volume in (0.2, 0.4, 0.6):  # a slider dragged: one change
            await player.set("vol.volume", volume)
        print(len(player.history.changes), player.history.changes[0].label)
        # > 1 set vol.volume
        await player.set("vol.mute", True, record=False)
        print(len(player.history.changes))
        # > 1

        token = origin.set("script")  # the changes made in this context are the script's
        await player.insert("audioamplify name=amp", after="vol")
        origin.reset(token)
        print(player.history.changes[-1].origin)
        # > script
        print(await player.revert("script"))
        # > [{'label': 'insert amp after vol'}]
        print([change.label for change in player.history.changes])
        # > ['set vol.volume']

        for i in range(150):  # two paths in turn: nothing merges
            if i % 2:
                await player.set("vol.mute", i % 4 == 3)
            else:
                await player.set("vol.volume", i / 200)
        print(len(player.history.changes))
        # > 100


if __name__ == "__main__":
    asyncio.run(main())
# --8<-- [end:history]
