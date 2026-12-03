"""A chat on the control page with an LLM about the running pipeline: `mixtape run --http PORT
--assistant MODEL`. Importing this needs the `assistant` extra:
`uv pip install 'mixtape[assistant]'`.

The agent is a pydanticAI one with two tools: `api` calls the player's HTTP API in process, as
the page does, and `logs` reads the process's logs. Reading, setting properties, `play`,
`pause`, `expose` and `perf.trial` run at once; other commands and verbose debug levels wait for the
user's approval on the page. Its property changes are journaled, to undo them.

    assistant = Assistant(player, "anthropic:claude-sonnet-4-5")
    async with serve(player, "127.0.0.1", 8080, assistant=assistant) as listening:
        ...

The server must listen on a loopback address only (`create_app` refuses others): the chat
spends the user's API key and can change the pipeline."""

import asyncio
import logging
from typing import Any

from pydantic_ai.models import Model
from starlette.types import ASGIApp

from ...features.perf.reader import RingTail, shared_tail
from ...player import Player
from .agent import Approve, Deps, build_agent
from .api import Api, Journal
from .logs import DebugLevels, LogStore

__all__ = ["Assistant"]


class Assistant:
    """The assistant of a served `player`, with `model`: a pydanticAI model, or its name such as
    `anthropic:claude-sonnet-4-5` with its API key in the environment. Raises pydanticAI's
    error for a model it cannot make.

    Give it to `serve`, which starts it; with `create_app`, start it yourself, `async with` or
    `start`/`close`. Started, it keeps the process's logs, the bus events and GStreamer's debug
    lines from the ring buffer logger's `tail` (the process's own unless given; the first use
    installs it)."""

    def __init__(self, player: Player, model: Model | str, *, tail: RingTail | None = None):
        self.player = player
        self.model = model if isinstance(model, str) else f"{model.system}:{model.model_name}"
        """The model's name, as the page shows it"""
        self.agent = build_agent(model)
        self.store = LogStore()
        self.levels = DebugLevels()
        self.journal = Journal(player)
        self.app: ASGIApp | None = None
        """The app the `api` tool calls: `create_app` sets it"""
        self.api = Api(player, self.journal, lambda: self.app)
        self._tail = tail
        self._reading: RingTail | None = None
        self._follower: asyncio.Task[None] | None = None

    def deps(self, approve: Approve) -> Deps:
        """What the tools of a chat that asks the user with `approve` use."""
        return Deps(self.player, self.api, self.store, self.levels, approve)

    async def undo(self) -> list[dict[str, Any]]:
        """Set back every property the assistant changed, the last first (see `Journal.undo`)."""
        return await self.journal.undo()

    async def start(self) -> None:
        """Keep the logs from now on. On the player's loop, once it is set up."""
        logging.getLogger().addHandler(self.store.handler)
        self._reading = self._tail or shared_tail()
        self._reading.add_listener(self.store.add_gst_lines)
        stream = self.player.events()
        self._follower = asyncio.create_task(self.store.follow(stream))
        self._follower.add_done_callback(lambda _: stream.close())

    async def close(self) -> None:
        """Stop keeping them, and set back the debug levels it raised."""
        logging.getLogger().removeHandler(self.store.handler)
        if self._reading is not None:
            self._reading.remove_listener(self.store.add_gst_lines)
            self._reading = None
        if self._follower is not None:
            self._follower.cancel()
            await asyncio.gather(self._follower, return_exceptions=True)
            self._follower = None
        self.levels.close()

    async def __aenter__(self) -> "Assistant":
        await self.start()
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()
