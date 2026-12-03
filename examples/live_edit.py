"""Change a playing pipeline: put an element in, set it, undo and redo.

python3 examples/live_edit.py
"""

# --8<-- [start:edit]
import asyncio

from mixtape import Player

DESCRIPTION = "audiotestsrc name=src is-live=true ! volume name=vol ! fakesink name=sink"


def route(player: Player) -> str:
    """The elements from `src` to the sink, in the order the data goes through them."""
    after = {link.source: link.sink for link in player.graph().links}
    names = ["src"]
    while names[-1] in after:
        names.append(after[names[-1]])
    return " ! ".join(names)


async def main() -> None:
    async with Player.from_description(DESCRIPTION) as player:
        await player.play()
        print(route(player))
        # > src ! vol ! sink

        keys = await player.insert("audioamplify name=amp amplification=2", after="vol")
        print(keys, route(player))
        # > ['amp'] src ! vol ! amp ! sink

        await player.set("amp.amplification", 4)
        print(await player.undo())
        # > set amp.amplification
        print(await player.undo(), "|", route(player))
        # > insert amp after vol | src ! vol ! sink

        print(await player.redo(), "|", route(player))
        # > insert amp after vol | src ! vol ! amp ! sink
        print(player.get("amp.amplification"))
        # > 2.0
        history = player.history
        print([change.label for change in history.changes], history.position)
        # > ['insert amp after vol', 'set amp.amplification'] 1


if __name__ == "__main__":
    asyncio.run(main())
# --8<-- [end:edit]
