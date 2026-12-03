"""Read the stream of a mixtapesink from your own program: print its config and count its frames.

python3 examples/preview_client.py
"""

# --8<-- [start:client]
import asyncio
import json
import struct

import websockets

from mixtape import Player
from mixtape.interfaces.http import serve

CONFIG, VIDEO, AUDIO = 0, 1, 2


async def watch(url: str, element: str, frames: int) -> None:
    # JPEG, so that the config below is the same with any encoder
    async with websockets.connect(f"{url}/api/streams/{element}?video=jpeg&audio=0") as ws:
        video = 0
        async for message in ws:
            assert isinstance(message, bytes)
            if message[0] == CONFIG:
                print("config", json.loads(message[1:]))
                # > config {'protocol': 1, 'video': {'codec': 'jpeg', 'width': 320, 'height': 240}, 'audio': None}
            elif message[0] == VIDEO:
                # the header: the kind, flags (bit 0: a key frame), the running time in µs
                # and the duration in µs
                _, flags, _, _ = struct.unpack(">BBqI", message[:14])
                video += 1
                if video == 1:
                    print("the first frame is a key frame:", bool(flags & 1))
                    # > the first frame is a key frame: True
                if video == frames:
                    break
        print("frames:", video)
        # > frames: 10


# --8<-- [end:client]


async def main() -> None:
    player = Player.from_description("videotestsrc is-live=true ! mixtapesink name=s")
    async with player, serve(player, "127.0.0.1", 0) as listening:
        await player.play()
        await watch(listening.url.replace("http://", "ws://"), "s", 10)


if __name__ == "__main__":
    asyncio.run(main())
