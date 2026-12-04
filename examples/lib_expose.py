"""Expose an element that has no name of its own, while the pipeline plays.

python3 examples/lib_expose.py
"""

# --8<-- [start:expose]
import asyncio

from mixtape import Player
from mixtape.exceptions import UnknownNameError

DESCRIPTION = "audiotestsrc is-live=true ! volume name=vol ! fakesink name=sink"


async def main() -> None:
    async with Player.from_description(DESCRIPTION) as player:
        await player.play()
        print(", ".join(player.describe().elements))
        # > vol, sink
        try:
            player.get("audiotestsrc0.freq")
        except UnknownNameError as exc:
            print(exc)
            # > 'audiotestsrc0' is not exposed: expose it with the command 'expose', name it, or use expose_all

        await player.invoke("expose", element="audiotestsrc0")
        print(", ".join(player.describe().elements))
        # > audiotestsrc0, vol, sink
        await player.set("audiotestsrc0.freq", 880)
        print(player.get("audiotestsrc0.freq"))
        # > 880.0


if __name__ == "__main__":
    asyncio.run(main())
# --8<-- [end:expose]
