"""Keep the changes in a file: a new player makes them again from it.

python3 examples/live_persist.py
"""

# --8<-- [start:persist]
import asyncio
import tempfile
from pathlib import Path

from mixtape import Player

DESCRIPTION = "audiotestsrc name=src is-live=true ! volume name=vol ! fakesink name=sink"


async def main() -> None:
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "edits.json"

        async with Player.from_description(DESCRIPTION) as player:
            print(await player.persist(path))  # a new file: nothing to make again
            # > []
            await player.insert("audioamplify name=amp", after="vol")
            await player.set("amp.amplification", 4.0)
        # a crash could have ended it here, a moment after the last change

        async with Player.from_description(DESCRIPTION) as player:
            print(await player.persist(path))
            # > [{'label': 'insert amp after vol'}, {'label': 'set amp.amplification'}]
            print(player.get("amp.amplification"))
            # > 4.0
            print(player.history.position)  # the changes can be undone, as before
            # > 2


if __name__ == "__main__":
    asyncio.run(main())
# --8<-- [end:persist]
