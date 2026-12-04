"""Serve a player with a mixtapesink from your own program, and read its viewers and its encoder.

python3 examples/preview_player.py
"""

# --8<-- [start:player]
import asyncio
import json

import websockets

from mixtape import Player
from mixtape.interfaces.http import serve


async def main() -> None:
    player = Player.from_description("videotestsrc is-live=true ! mixtapesink name=s")
    async with player, serve(player, "127.0.0.1", 0) as listening:
        await player.play()
        print("viewers:", player.get("s.viewers"))
        # > viewers: 0

        # the name of the H.264 encoder that the element found, "" when there is none
        video = "h264" if player.get("s.encoder") else "jpeg"
        url = listening.url.replace("http://", "ws://")
        async with websockets.connect(f"{url}/api/streams/s?video={video}&audio=0") as ws:
            config = json.loads((await ws.recv())[1:])  # the first message: its config
            print("viewers:", player.get("s.viewers"))
            # > viewers: 1
            print("size:", config["video"]["width"], "x", config["video"]["height"])
            # > size: 320 x 240


# --8<-- [end:player]


if __name__ == "__main__":
    asyncio.run(main())
