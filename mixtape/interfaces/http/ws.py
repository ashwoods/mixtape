"""The `/api/events` WebSocket: the player's events out, commands and sets in.

The messages both ways are the models of `interfaces.protocol`: the server sends a snapshot of
the model, the values, the graph and the history, then one message per event, and a `reply` to
each of the client's, which runs a command or sets properties in order. A message of the client
that is not valid JSON or not one of `ClientMessage` gets a 422 error reply that says what is
wrong with it.

NaN and infinities are sent as null, as REST sends them. A client that stays more than
`SEND_BUFFER` messages behind for `SEND_GRACE` seconds, or falls `SEND_BYTES` behind, is
dropped, with a close 1013 when it still reads: it gets the snapshot again when it reconnects.
"""

import asyncio
import json
import logging
from collections.abc import Awaitable
from typing import Any

from fastapi import WebSocket
from pydantic import ValidationError
from starlette.websockets import WebSocketDisconnect, WebSocketState

from ...exceptions import InvalidValueError, MixTapeError
from ...player import Player
from ..encoding import encode_json
from ..messages import EventEncoder
from ..protocol import CLIENT_MESSAGE, CommandRequest, ReplyError, ReplyMessage, SetRequest
from ..values import read_values, set_values
from .errors import INTERNAL_ERROR, describe_error
from .security import check_headers

logger = logging.getLogger(__name__)

WS_POLICY_VIOLATION = 1008
WS_GOING_AWAY = 1001
WS_TRY_AGAIN_LATER = 1013
SEND_BUFFER = 256
"""The messages a client may fall behind by, past the socket's own buffers: they wait for it in
memory."""
SEND_GRACE = 2.0
"""Seconds a client more than `SEND_BUFFER` behind has to catch up: a burst of events puts it
that far behind in one go, however fast it reads."""
SEND_BYTES = 16 * 1024 * 1024
"""The bytes a client may fall behind by, grace or not."""
CLOSE_TIMEOUT = 2.0
"""Seconds to send the close frame: a client that does not read never takes it."""


def _request(message: Any) -> CommandRequest | SetRequest:
    """The client's message as its model. One that is not raises InvalidValueError with
    pydantic's errors, located in the message: `args`, not `command.args`."""
    try:
        return CLIENT_MESSAGE.validate_python(message)
    except ValidationError as exc:
        errors: list[dict[str, Any]] = []
        reasons: list[str] = []
        for error in exc.errors(include_url=False, include_context=False):
            loc = error["loc"][1:]  # without the tag of the union, `command` or `set`
            errors.append({**error, "loc": loc})
            reasons.append(f"{'.'.join(map(str, loc))}: {error['msg']}" if loc else error["msg"])
        raise InvalidValueError(f"Invalid message: {'; '.join(reasons)}", errors) from None


async def _dispatch(player: Player, message: Any) -> Any:
    """Run a client message and return its result."""
    match _request(message):
        case CommandRequest(command=name, args=args):
            return await player.invoke(name, **(args or {}))
        case SetRequest(set=values):
            await set_values(player, values)
            return read_values(player, {path: path for path in values})


def _error(exc: Exception) -> ReplyError:
    """The error of a reply: the body REST would answer with, and its status."""
    if isinstance(exc, MixTapeError):
        status, body = describe_error(exc)
    else:
        logger.exception("A WebSocket message failed")
        status, body = 500, INTERNAL_ERROR
    return ReplyError(status=status, **body)


async def serve_events(
    websocket: WebSocket,
    player: Player,
    *,
    loopback: bool,
    allowed_hosts: frozenset[str],
) -> None:
    """Serve one client until it disconnects or the player ends its events."""
    if (
        problem := check_headers(websocket.headers, loopback=loopback, allowed_hosts=allowed_hosts)
    ) is not None:
        await websocket.close(code=WS_POLICY_VIOLATION, reason=problem)
        return
    await websocket.accept()
    stream = player.events(position=True)  # before the snapshot: nothing falls between them
    encoder = EventEncoder(player)
    snapshot = encoder.snapshot()
    outbox: asyncio.Queue[str] = asyncio.Queue()  # one writer: whole and in the order sent
    queued = 0  # the bytes in it: JSON as `json.dumps` writes it is ASCII
    behind = asyncio.Event()  # the client cannot keep up
    grace: asyncio.TimerHandle | None = None  # it is more than SEND_BUFFER behind: till when

    def send(text: str) -> None:
        nonlocal queued, grace
        outbox.put_nowait(text)
        queued += len(text)
        if queued > SEND_BYTES:
            behind.set()
        elif grace is None and outbox.qsize() > SEND_BUFFER:
            grace = asyncio.get_running_loop().call_later(SEND_GRACE, behind.set)

    async def write() -> None:
        nonlocal queued, grace
        while True:
            text = await outbox.get()
            try:
                await websocket.send_text(text)
            except (WebSocketDisconnect, RuntimeError):
                return  # the client left
            outbox.task_done()
            queued -= len(text)
            if grace is not None and outbox.qsize() <= SEND_BUFFER:
                grace.cancel()  # it caught up
                grace = None

    async def forward() -> None:
        async for event in stream:
            try:  # a message the model refuses is a ValueError too
                if (message := encoder.encode(event)) is None:
                    continue
                text = encode_json(message)
            except ValueError:
                logger.exception("Could not send %r", event)
                continue
            send(text)
            if behind.is_set():
                return  # it is dropped: encode no more for it
        await outbox.join()  # the player is done: its last events go out before the close

    commands: set[asyncio.Task[None]] = set()

    async def handle(data: str | bytes) -> None:
        request_id = None
        try:
            try:
                message = json.loads(data)
            except ValueError as exc:
                raise InvalidValueError(f"Invalid JSON: {exc}") from exc
            if isinstance(message, dict):
                request_id = message.get("id")
            result = await _dispatch(player, message)
            text = encode_json(ReplyMessage(id=request_id, result=result))  # an object fails
        except Exception as exc:
            text = encode_json(ReplyMessage(id=request_id, error=_error(exc)))
        # after the events the command published: forward's turn to send them is already due
        await asyncio.sleep(0)
        send(text)

    async def receive() -> None:
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                return
            # a command awaits (`play`, `eos`): as a task, so the events keep streaming
            task = asyncio.create_task(handle(message.get("text") or message.get("bytes") or ""))
            commands.add(task)
            task.add_done_callback(commands.discard)

    tasks: list[asyncio.Task[Any]] = []
    try:
        for message in snapshot:  # first, before any event or reply
            send(encode_json(message))
        tasks = [asyncio.create_task(c) for c in (forward(), receive(), write(), behind.wait())]
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        stream.close()
        if grace is not None:
            grace.cancel()
        pending: list[Awaitable[object]] = [*tasks, *commands]
        for task in (*tasks, *commands):
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        if websocket.application_state == WebSocketState.CONNECTED:
            if behind.is_set():
                logger.warning(
                    "A client fell %d messages, %d bytes behind: closing it",
                    outbox.qsize(),
                    queued,
                )
            code = WS_TRY_AGAIN_LATER if behind.is_set() else WS_GOING_AWAY
            try:
                await asyncio.wait_for(websocket.close(code=code), CLOSE_TIMEOUT)
            except (WebSocketDisconnect, RuntimeError, TimeoutError):
                pass  # the client left meanwhile, or does not read
