"""The `/api/streams/{element}` WebSocket: what a `mixtapesink` encodes, to watch in a browser.

The element is named as in `/api/elements/{element}`: its key, which can have a slash (`%2F`).
It is looked up when the client connects, so a sink added later by a live change can be
watched. The query has two options:

    video=h264|jpeg|none     what to watch (default h264); `jpeg` needs no H.264 encoder
    audio=0|1                whether to hear it (default 1)

Server to client, one binary frame per message of the element's wire protocol, without the
length it has on its socket: byte 0 is the kind (0 config, 1 video, 2 audio). A config is JSON,
sent first and when the stream changes; a media message is a flags byte (bit 0: a key frame), an
i64 big-endian running time in µs, a u32 big-endian duration in µs and the payload (see
`sink/src/protocol.rs`). The first video message is a key frame. Nothing is read from the client.

The server closes with 1008 for an element that is unknown or no `mixtapesink`, a bad option,
or a viewer the element refused (its warning says why); with 1001 when the element ends the
stream (it went to NULL, or its pad was released); and with 1013 when the client stays more than
`SEND_TIMEOUT` seconds on one message. The element drops what a slow viewer cannot take, so
this is rare; one message at a time is held in memory. A client that leaves is dropped from the
element at once.
"""

import asyncio
import contextlib
import logging
import socket

from fastapi import WebSocket
from starlette.websockets import WebSocketDisconnect, WebSocketState

from ...player import Player
from .security import check_headers
from .ws import CLOSE_TIMEOUT, WS_GOING_AWAY, WS_POLICY_VIOLATION, WS_TRY_AGAIN_LATER

logger = logging.getLogger(__name__)

SINK_FACTORY = "mixtapesink"
VIDEO = ("h264", "jpeg", "none")
SEND_TIMEOUT = 10.0
"""Seconds the client has to take one message: it is not read from the element meanwhile."""
MAX_REASON = 123
"""The bytes of a WebSocket close reason."""


async def _refuse(websocket: WebSocket, reason: str) -> None:
    await websocket.close(
        code=WS_POLICY_VIOLATION, reason=reason.encode()[:MAX_REASON].decode("utf-8", "ignore")
    )


async def serve_stream(
    websocket: WebSocket,
    player: Player,
    key: str,
    *,
    loopback: bool,
    allowed_hosts: frozenset[str],
) -> None:
    """Pipe the stream of the `mixtapesink` `key` to the client until either ends."""
    if (
        problem := check_headers(websocket.headers, loopback=loopback, allowed_hosts=allowed_hosts)
    ) is not None:
        await websocket.close(code=WS_POLICY_VIOLATION, reason=problem)
        return
    await websocket.accept()  # a refusal before it is a bare 403: the client never reads why
    video = websocket.query_params.get("video", "h264")
    audio = websocket.query_params.get("audio", "1")
    if video not in VIDEO:
        await _refuse(websocket, f"Bad video {video!r}: use {', '.join(VIDEO)}")
        return
    if audio not in ("0", "1"):
        await _refuse(websocket, f"Bad audio {audio!r}: use 0 or 1")
        return
    if (element := player.element_keys().get(key)) is None:
        await _refuse(websocket, f"Unknown element {key!r}")
        return
    factory = element.get_factory()  # None for a pipeline
    if factory is None or factory.get_name() != SINK_FACTORY:
        await _refuse(websocket, f"{key!r} is not a {SINK_FACTORY}")
        return
    fd = element.emit("connect", video, audio == "1")  # does not block
    if fd < 0:
        await _refuse(websocket, f"{key!r} refused the viewer: see its warning")
        return
    sock = socket.socket(fileno=fd)  # ours to close: the element drops the viewer when we do
    try:
        reader, writer = await asyncio.open_unix_connection(sock=sock)
    except BaseException:
        sock.close()
        raise
    behind = False

    async def pipe() -> None:
        nonlocal behind
        while True:
            try:
                size = int.from_bytes(await reader.readexactly(4), "big")
                message = await reader.readexactly(size)
            except (asyncio.IncompleteReadError, ConnectionError):
                return  # the element ended the stream
            try:
                await asyncio.wait_for(websocket.send_bytes(message), SEND_TIMEOUT)
            except TimeoutError:
                behind = True
                return
            except (WebSocketDisconnect, RuntimeError):
                return  # the client left

    async def client_gone() -> None:
        while (await websocket.receive())["type"] != "websocket.disconnect":
            pass

    tasks = [asyncio.create_task(pipe()), asyncio.create_task(client_gone())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        writer.close()  # before the close frame, which a slow client can hold up
        with contextlib.suppress(OSError):
            await writer.wait_closed()
        if websocket.application_state == WebSocketState.CONNECTED:
            if behind:
                logger.warning(
                    "A viewer of %r took more than %ss to read a message", key, SEND_TIMEOUT
                )
            code = WS_TRY_AGAIN_LATER if behind else WS_GOING_AWAY
            try:
                await asyncio.wait_for(websocket.close(code=code), CLOSE_TIMEOUT)
            except (WebSocketDisconnect, RuntimeError, TimeoutError):
                pass  # the client left meanwhile, or does not read
