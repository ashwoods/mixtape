"""Run the app with uvicorn in the current asyncio loop, next to the player."""

import asyncio
import contextlib
import socket
from collections.abc import AsyncIterator, Collection, Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING

import uvicorn

from ...player import Player
from .app import create_app

if TYPE_CHECKING:  # the assistant extra's, imported only when there is one
    from ..assistant import Assistant


class Server(uvicorn.Server):
    """A uvicorn server that leaves the signals to its caller: uvicorn would take over
    SIGINT and SIGTERM with `signal.signal`, and the player's owner handles those itself.
    Stop it with `should_exit = True`."""

    @contextlib.contextmanager
    def capture_signals(self) -> Iterator[None]:
        yield


@dataclass(frozen=True)
class Listening:
    """Where a running server listens."""

    host: str
    port: int
    """The port it got, when 0 was asked for"""

    @property
    def url(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"http://{host}:{self.port}"


def _bind(host: str, port: int) -> socket.socket:
    """Bind the listening socket ourselves: a port in use is an OSError here, where uvicorn
    would log it and `sys.exit`. A name that does not resolve is a `socket.gaierror`, which
    `socket.create_server` would turn into a plain `OSError`."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    socket.getaddrinfo(host, port, family, socket.SOCK_STREAM)
    return socket.create_server((host, port), family=family)


@contextlib.asynccontextmanager
async def serve(
    player: Player,
    host: str,
    port: int,
    *,
    allowed_hosts: Collection[str] = (),
    log_level: int | str = "warning",
    assistant: "Assistant | None" = None,
) -> AsyncIterator[Listening]:
    """Serve `player` over HTTP in the running loop until the block ends.

    It returns once the server listens, with where it does (`port` may be 0). It raises
    `OSError` when the address cannot be bound. `allowed_hosts` are more names that a
    request's Host may have, as [`create_app`][mixtape.interfaces.http.create_app] says; it is
    not authentication. `log_level` is uvicorn's own; its loggers
    use the logging configuration of the process. An `assistant` is served too, as
    `create_app` says, and runs while the server does."""
    # refuses bad names, and an assistant off loopback, first
    app = create_app(player, host=host, allowed_hosts=allowed_hosts, assistant=assistant)
    sock = _bind(host, port)
    config = uvicorn.Config(
        app,
        log_level=log_level,
        log_config=None,
        lifespan="off",
        timeout_graceful_shutdown=5,
    )
    server = Server(config)
    task: asyncio.Task[None] | None = None
    try:
        if assistant is not None:
            await assistant.start()
        task = asyncio.create_task(server.serve([sock]))
        while not server.started:
            if task.done():
                await task  # it ended before it listened: raise why
                raise RuntimeError("The HTTP server stopped before it started")
            await asyncio.sleep(0.01)
        yield Listening(host, sock.getsockname()[1])
    finally:
        server.should_exit = True
        if task is not None:
            await task
        sock.close()
        if assistant is not None:
            await assistant.close()
