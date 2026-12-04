"""End a stream with an EOS, and play it again.

python3 examples/lib_ended.py
"""

# --8<-- [start:ended]
import asyncio

from mixtape import Player

DESCRIPTION = "videotestsrc is-live=true ! fakesink"


async def main() -> None:
    async with Player.from_description(DESCRIPTION) as player:
        await player.play()
        print("playing:", player.ended)
        # > playing: False

        await player.eos()
        print("after the EOS:", player.ended, player.state.value_nick)
        # > after the EOS: True playing

        await player.play()  # at the EOS, plays the stream again from the start
        print("played again:", player.ended)
        # > played again: False


if __name__ == "__main__":
    asyncio.run(main())
# --8<-- [end:ended]
