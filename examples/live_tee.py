"""The other edits: a branch of a tee that records to a file, taken off again, an element
swapped and an element taken out.

python3 examples/live_tee.py
"""

# --8<-- [start:tee]
import asyncio
import tempfile
import wave
from pathlib import Path

from mixtape import Player

DESCRIPTION = "audiotestsrc name=src is-live=true ! tee name=t ! queue name=q ! fakesink name=sink"


def links(player: Player) -> str:
    return ", ".join(sorted(f"{link.source} ! {link.sink}" for link in player.graph().links))


async def main() -> None:
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "tap.wav"
        async with Player.from_description(DESCRIPTION) as player:
            await player.play()
            print(links(player))
            # > q ! sink, src ! t, t ! q

            record = f"queue name=rq ! wavenc name=enc ! filesink name=rec location={path}"
            print(await player.branch("t", record))
            # > ['rq', 'enc', 'rec']
            print(links(player))
            # > enc ! rec, q ! sink, rq ! enc, src ! t, t ! q, t ! rq
            await asyncio.sleep(0.5)

            await player.prune("rq")  # the EOS reaches wavenc: the file is finished
            print(links(player))
            # > q ! sink, src ! t, t ! q
            with wave.open(str(path)) as wav:
                print(wav.getnframes() > 0)
                # > True

            print(await player.replace("q", by="queue name=q2 max-size-buffers=5"))
            # > ['q2']
            await player.remove("q2")
            print(links(player))
            # > src ! t, t ! sink
            print([change.label for change in player.history.changes])
            # > ['branch t: rq ! enc ! rec', 'prune rq', 'replace q by q2', 'remove q2']


if __name__ == "__main__":
    asyncio.run(main())
# --8<-- [end:tee]
