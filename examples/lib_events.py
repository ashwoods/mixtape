"""Read a player's events.

python3 examples/lib_events.py
"""

# --8<-- [start:events]
import asyncio

from mixtape import Player
from mixtape.events import (
    ElementError,
    ElementWarning,
    Eos,
    Position,
    PropertyChanged,
    StateChanged,
)


async def main() -> None:
    description = "videotestsrc name=src num-buffers=45 ! fakesink sync=true"  # 1.5 s
    async with Player.from_description(description) as player:
        events = player.events(position=True)
        await player.set("src.pattern", "ball")
        await player.play()
        moving = False
        async for event in events:
            match event:
                case PropertyChanged(path="src.pattern", value=value):  # not `ended`'s
                    print(f"src.pattern = {value}")
                    # > src.pattern = ball
                case StateChanged(new=state) if state.value_nick == "playing":
                    print("playing")
                    # > playing
                case Position(position=position) if position and not moving:
                    print("the position moves")
                    # > the position moves
                    moving = True
                case ElementWarning(message=message):
                    print("warning:", message)
                case ElementError(error=error):
                    print("error:", error.message)
                    break
                case Eos():
                    print("end of stream")
                    # > end of stream
                    break


if __name__ == "__main__":
    asyncio.run(main())
# --8<-- [end:events]
