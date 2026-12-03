"""The `api` tool's side of the app: which calls it may make, which need the user's approval,
and the call itself, in process, whose changes the player's history records with the origin
`assistant`, for its undo."""

import asyncio
import json
import logging
from collections.abc import Callable
from typing import Any, Literal
from urllib.parse import unquote

from starlette.types import ASGIApp, Message, Scope

from ...player import Player
from ...player.history import origin
from ..http.errors import INTERNAL_ERROR

logger = logging.getLogger(__name__)

Method = Literal["GET", "PATCH", "POST"]

ORIGIN = "assistant"
"""The origin of the changes the assistant's calls make, in the player's history"""

RESULT_CAP = 16_000
"""Characters of a result the model gets; the rest is cut, with a note"""
READ_PATHS = ("/openapi.json", "/api/model", "/api/graph", "/api/properties")
ELEMENTS = "/api/elements/"
COMMANDS = "/api/commands/"
FREE_COMMANDS = frozenset({"play", "pause", "expose", "perf.trial"})
"""The commands the agent runs without asking: the others (stop, eos, seek, a player's own),
and a play that starts the stream again at its end, need the user's approval"""

ROUTES = (
    "GET /openapi.json, /api/model, /api/graph, /api/properties or /api/elements/KEY; "
    "PATCH /api/properties or /api/elements/KEY; POST /api/commands/NAME"
)


def refusal(method: str, path: str) -> str | None:
    """Why the tool does not make this call, or None when it may."""
    route = path.partition("?")[0]
    if method == "GET" and (route in READ_PATHS or _key(route, ELEMENTS)):
        return None
    if method == "PATCH" and (route == "/api/properties" or _key(route, ELEMENTS)):
        return None
    if method == "POST" and _key(route, COMMANDS):
        return None
    return f"Refused: this tool does not call {method} {path}. It calls {ROUTES}."


def _key(route: str, prefix: str) -> str | None:
    """The element key or command name in `route` after `prefix`, unquoted, or None."""
    if not route.startswith(prefix) or len(route) == len(prefix):
        return None
    return unquote(route.removeprefix(prefix))


def approval_reason(
    player: Player, method: str, path: str, body: dict[str, Any] | None
) -> str | None:
    """Why the call needs the user's approval, in a few words for the page, or None."""
    name = _key(path.partition("?")[0], COMMANDS)
    if method == "POST" and name == "play" and player.ended:
        return (
            "Play the stream again from the start: its sources start again, and a filesink "
            "writes its file again"
        )
    if method != "POST" or name is None or name in FREE_COMMANDS:
        return None
    reason = f"Run the command {name!r}"
    if (command := player.describe().commands.get(name)) is not None and command.description:
        reason += f": {command.description.splitlines()[0]}"
    if body:
        reason += f" Arguments: {compact(body)}"
    return reason


def compact(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, default=str)


def cap(text: str, limit: int = RESULT_CAP) -> str:
    """`text`, cut to `limit` characters with a note that says how much was cut."""
    if len(text) <= limit:
        return text
    return (
        f"{text[:limit]}\n[cut: showed {limit} of {len(text)} characters; ask a narrower path, "
        "such as /api/elements/KEY instead of /api/model]"
    )


async def call_app(app: ASGIApp, method: str, target: str, body: bytes) -> tuple[int, bytes]:
    """Call `app` in process, as a client on this machine would over HTTP: the Host is
    127.0.0.1 and there is no Origin, so the app's guard lets it in. Returns the status and the
    body."""
    path, _, query = target.partition("?")
    scope: Scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": unquote(path),
        "raw_path": path.encode(),
        "query_string": query.encode(),
        "root_path": "",
        "headers": [
            (b"host", b"127.0.0.1"),
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode()),
        ],
        "client": ("127.0.0.1", 0),
        "server": ("127.0.0.1", 80),
    }
    status = 500
    chunks: list[bytes] = []
    done = asyncio.Event()
    asked = False

    async def receive() -> Message:
        nonlocal asked
        if not asked:
            asked = True
            return {"type": "http.request", "body": body, "more_body": False}
        await done.wait()  # the client stays until the response is complete
        return {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        nonlocal status
        if message["type"] == "http.response.start":
            status = message["status"]
        elif message["type"] == "http.response.body":
            chunks.append(message.get("body", b""))
            if not message.get("more_body", False):
                done.set()

    try:
        await app(scope, receive, send)
    except Exception:  # the app answered 500 already, and raises it again for the server's log
        logger.exception("The assistant's call %s %s failed", method, target)
        if not done.is_set():
            return 500, compact(INTERNAL_ERROR).encode()
    return status, b"".join(chunks)


class Api:
    """The calls of the `api` tool to the app of `app()`, with the origin `assistant`."""

    def __init__(self, app: Callable[[], ASGIApp | None]):
        self._app = app

    async def call(self, method: Method, path: str, body: dict[str, Any] | None) -> str:
        """Make the call, which `refusal` allows, and return its result as compact text: the
        JSON for a success, `HTTP status: JSON` for an error, cut at `RESULT_CAP`."""
        if (app := self._app()) is None:
            return "The API is not served yet"
        raw = b"" if method == "GET" else json.dumps(body or {}).encode()
        token = origin.set(ORIGIN)  # the app's handling, in tasks of its own, inherits it
        try:
            status, answer = await call_app(app, method, path, raw)
        finally:
            origin.reset(token)
        try:
            text = compact(json.loads(answer))
        except ValueError:
            text = answer.decode("utf-8", "replace")
        return cap(text if 200 <= status < 300 else f"HTTP {status}: {text}")
