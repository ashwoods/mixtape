"""The `/api/assistant/chat` WebSocket: one chat per connection, with its own history. The
changes it undoes are the assistant's in the player's history, shared by every chat.

Client to server, one JSON object per message:

    {"type": "prompt", "text"}                start a turn; refused while one runs
    {"type": "approve", "id", "approved"}     answer an `approval`
    {"type": "cancel"}                        stop the turn: a running command is cancelled
    {"type": "undo"}                          undo every change the assistant made
    {"type": "reset"}                         forget the history (not while a turn runs)

Server to client:

    {"type": "hello", "model", "changes"}     first: the model, and the changes to undo
    {"type": "text", "delta"}                 the answer as it streams
    {"type": "tool_call", "id", "name", "args"}
    {"type": "tool_result", "id", "content", "outcome"}   content cut for the page; outcome
                                              success, failed, denied, interrupted or retried
    {"type": "approval", "id", "name", "args", "reason"}  the turn waits for an `approve`
    {"type": "done", "usage": {"requests", "input_tokens", "output_tokens"}}
    {"type": "cancelled"}                     the turn ended on a `cancel`
    {"type": "error", "detail"}               a bad message, or the model's error, which ends
                                              the turn, not the connection
    {"type": "undone", "changes": [{"label"[, "error"]}]}   the last first
    {"type": "changes", "count"}              the count of the assistant's changes changed

A disconnect cancels the turn."""

import asyncio
import json
import logging
from typing import TYPE_CHECKING, Any

from fastapi import WebSocket
from pydantic_ai import (
    AgentRunResultEvent,
    FunctionToolCallEvent,
    FunctionToolResultEvent,
    PartDeltaEvent,
    PartStartEvent,
)
from pydantic_ai.messages import ModelMessage, TextPart, TextPartDelta
from starlette.websockets import WebSocketDisconnect, WebSocketState

from ...events import EventStream, HistoryChanged
from ..encoding import encode_json
from ..http.security import check_headers
from .agent import USAGE_LIMITS
from .api import cap

if TYPE_CHECKING:
    from . import Assistant

logger = logging.getLogger(__name__)

WS_POLICY_VIOLATION = 1008
WS_GOING_AWAY = 1001
CLOSE_TIMEOUT = 2.0
PAGE_CAP = 4000
"""Characters of a tool's result that the page gets"""


async def serve_chat(
    websocket: WebSocket,
    assistant: "Assistant",
    *,
    loopback: bool,
    allowed_hosts: frozenset[str],
) -> None:
    """Serve one chat until the client disconnects."""
    if (
        problem := check_headers(websocket.headers, loopback=loopback, allowed_hosts=allowed_hosts)
    ) is not None:
        await websocket.close(code=WS_POLICY_VIOLATION, reason=problem)
        return
    await websocket.accept()
    await _Chat(websocket, assistant).run()


class _Chat:
    def __init__(self, websocket: WebSocket, assistant: "Assistant") -> None:
        self.websocket = websocket
        self.assistant = assistant
        self.history: list[ModelMessage] = []
        self.turn: asyncio.Task[None] | None = None
        self.pending: dict[str, asyncio.Future[bool]] = {}  # approvals, by tool call id
        self.outbox: asyncio.Queue[dict[str, Any]] = asyncio.Queue()  # one writer, in order

    def send(self, message: dict[str, Any]) -> None:
        self.outbox.put_nowait(message)

    @property
    def running(self) -> bool:
        return self.turn is not None and not self.turn.done()

    async def run(self) -> None:
        stream = self.assistant.player.events()  # before the count: nothing falls between
        count = self.assistant.changes()
        self.send({"type": "hello", "model": self.assistant.model, "changes": count})
        writer = asyncio.create_task(self._write())
        counter = asyncio.create_task(self._count(stream, count))
        try:
            await self._receive()
        finally:
            stream.close()
            counter.cancel()
            await asyncio.gather(counter, return_exceptions=True)
            if self.turn is not None:
                self.turn.cancel()
                await asyncio.gather(self.turn, return_exceptions=True)
            writer.cancel()
            await asyncio.gather(writer, return_exceptions=True)
            if self.websocket.application_state == WebSocketState.CONNECTED:
                try:
                    await asyncio.wait_for(self.websocket.close(WS_GOING_AWAY), CLOSE_TIMEOUT)
                except (WebSocketDisconnect, RuntimeError, TimeoutError):
                    pass  # the client left meanwhile

    async def _count(self, stream: EventStream, count: int) -> None:
        """Send the count of the assistant's changes whenever the history changes it."""
        async for event in stream:
            if isinstance(event, HistoryChanged):
                if (now := self.assistant.changes(event.history)) != count:
                    count = now
                    self.send({"type": "changes", "count": count})

    async def _write(self) -> None:
        while True:
            message = await self.outbox.get()
            try:
                await self.websocket.send_text(encode_json(message))
            except (WebSocketDisconnect, RuntimeError):
                return  # the client left

    async def _receive(self) -> None:
        while True:
            message = await self.websocket.receive()
            if message["type"] == "websocket.disconnect":
                return
            try:
                await self._handle(json.loads(message.get("text") or message.get("bytes") or ""))
            except (ValueError, TypeError, KeyError) as exc:
                self.send({"type": "error", "detail": f"Invalid message: {exc}"})

    async def _handle(self, message: Any) -> None:
        if not isinstance(message, dict):
            raise ValueError("a message must be a JSON object")
        match message.get("type"):
            case "prompt":
                text = message["text"]
                if not isinstance(text, str) or not text.strip():
                    raise ValueError('"text" must be a non-empty string')
                if self.running:
                    self.send({"type": "error", "detail": "A turn is running: wait, or cancel it"})
                else:
                    self.turn = asyncio.create_task(self._turn(text))
                    self.turn.add_done_callback(self._ended)
            case "approve":
                future = self.pending.get(message["id"])
                if future is None or future.done():
                    raise ValueError(f"no approval {message['id']!r} is pending")
                future.set_result(message.get("approved") is True)
            case "cancel":
                if self.turn is not None:
                    self.turn.cancel()
            case "undo":
                self.send({"type": "undone", "changes": await self.assistant.undo()})
            case "reset":
                if self.running:
                    self.send({"type": "error", "detail": "A turn is running: cancel it first"})
                else:
                    self.history = []
            case other:
                raise ValueError(f"unknown type {other!r}")

    async def _turn(self, prompt: str) -> None:
        deps = self.assistant.deps(self._approve)
        try:
            async with self.assistant.agent.run_stream_events(
                prompt, message_history=self.history, deps=deps, usage_limits=USAGE_LIMITS
            ) as stream:
                async for event in stream:
                    self._event(event)
        except Exception as exc:  # the model's or the provider's: the chat goes on
            logger.warning("The assistant's turn failed: %s", exc)
            self.send({"type": "error", "detail": str(exc) or type(exc).__name__})
        finally:
            for future in self.pending.values():
                future.cancel()

    def _ended(self, turn: asyncio.Task[None]) -> None:
        """Say a cancelled turn ended, also one cancelled before it began."""
        if turn.cancelled():
            self.send({"type": "cancelled"})

    def _event(self, event: object) -> None:
        if isinstance(event, PartStartEvent) and isinstance(event.part, TextPart):
            if event.part.content:
                self.send({"type": "text", "delta": event.part.content})
        elif isinstance(event, PartDeltaEvent) and isinstance(event.delta, TextPartDelta):
            if event.delta.content_delta:
                self.send({"type": "text", "delta": event.delta.content_delta})
        elif isinstance(event, FunctionToolCallEvent):
            part = event.part
            try:
                args: Any = part.args_as_dict()
            except ValueError:
                args = part.args  # not JSON: as the model sent it
            self.send(
                {"type": "tool_call", "id": part.tool_call_id, "name": part.tool_name, "args": args}
            )
        elif isinstance(event, FunctionToolResultEvent):
            result = event.part
            self.send(
                {
                    "type": "tool_result",
                    "id": result.tool_call_id,
                    "content": cap(result.model_response_str(), PAGE_CAP),
                    "outcome": result.outcome,
                }
            )
        elif isinstance(event, AgentRunResultEvent):
            self.history = event.result.all_messages()
            usage = event.result.usage
            self.send(
                {
                    "type": "done",
                    "usage": {
                        "requests": usage.requests,
                        "input_tokens": usage.input_tokens,
                        "output_tokens": usage.output_tokens,
                    },
                }
            )

    async def _approve(self, call_id: str, name: str, args: dict[str, Any], reason: str) -> bool:
        future = asyncio.get_running_loop().create_future()
        self.pending[call_id] = future
        self.send({"type": "approval", "id": call_id, "name": name, "args": args, "reason": reason})
        try:
            return await future
        finally:
            self.pending.pop(call_id, None)
