"""A player of your own: a test card and a tone, an alias for each, and a command that changes the
pipeline while it plays.

mixtape run --http 8047 examples/studio.py:Studio
"""

# --8<-- [start:player]
from typing import Literal

from mixtape import Player, command, prop

Pattern = Literal["smpte", "ball", "snow"]


class Studio(Player):
    description = (
        "videotestsrc name=cam is-live=true pattern=ball ! timeoverlay name=clock ! tee name=t"
        "  t. ! queue ! fakesink name=screen"
        "  t. ! queue ! videoscale ! video/x-raw,width=160,height=120 ! fakesink name=thumb"
        "  audiotestsrc name=tone is-live=true wave=ticks ! volume name=vol ! fakesink name=speaker"
    )

    gain = prop("vol.volume", description="The tone's level, 1 is unchanged")
    pattern = prop("cam.pattern", description="The test pattern")

    @command
    async def show(self, pattern: Pattern = "smpte") -> str:
        """Show a test pattern."""
        await self.set("pattern", pattern)
        return pattern

    @command
    async def mirror(self, on: bool = True) -> bool:
        """Mirror the picture: put a videoflip in after the clock, or take it out."""
        mirrored = "flip" in self.graph().nodes
        if on and not mirrored:
            await self.insert("videoflip name=flip method=horizontal-flip", after="clock")
        elif mirrored and not on:
            await self.remove("flip")
        return on


# --8<-- [end:player]
