"""The FastAPI app that exposes a player: REST, a WebSocket and a page.

Every handler is a coroutine on the loop the server runs in, which is the player's. The
REST arguments are validated by the player, not by FastAPI, so a bad value has one error
format everywhere; the OpenAPI schema only documents them."""

import importlib.metadata
import importlib.resources
import json
from collections.abc import Awaitable, Callable, Collection
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI, Request, Response, WebSocket
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse

from ...exceptions import InvalidValueError, MixTapeError, UnknownNameError
from ...hints import did_you_mean
from ...spec import ElementSpec, HistorySpec
from ...perf.metrics import units_script
from ...player import Player
from ..encoding import jsonable
from ..protocol import ws_schema
from ..values import read_values, set_values
from .errors import INTERNAL_ERROR, describe_error, error_responses
from .security import allowed_host_names, check_headers, is_loopback
from .streams import serve_stream
from .ws import serve_events

if TYPE_CHECKING:  # the assistant extra's, imported only when there is one
    from ..assistant import Assistant

STATIC = {
    "mixtape.css": ("web/mixtape.css", "text/css"),
    "graph.js": ("web/graph.js", "text/javascript"),
    "perf.js": ("web/perf.js", "text/javascript"),
    "preview.js": ("web/preview.js", "text/javascript"),
    "assistant.js": ("web/assistant.js", "text/javascript"),
    "uPlot.iife.min.js": ("web/vendor/uplot/uPlot.iife.min.js", "text/javascript"),
    "uPlot.min.css": ("web/vendor/uplot/uPlot.min.css", "text/css"),
}
"""The files the page loads besides itself, by name: where they are in the package, and their
type. The perf report inlines the same files, but for `assistant.js` and `preview.js`, which need
a running player. `metrics.js` is the exception: it is generated,
from the metrics `perf` measures."""

NO_FRAMING = {"X-Frame-Options": "DENY", "Content-Security-Policy": "frame-ancestors 'none'"}
"""On every response: another site must not frame the page, whose own requests would pass the
Host and Origin checks, and trick a click into a command."""


async def _json_object(request: Request) -> dict[str, Any]:
    """The JSON object in the body; an empty body is `{}`."""
    raw = await request.body()
    if not raw.strip():
        return {}
    try:
        body = json.loads(raw)
    except ValueError as exc:
        raise InvalidValueError(f"Invalid JSON body: {exc}") from exc
    if not isinstance(body, dict):
        raise InvalidValueError("The body must be a JSON object")
    return body


def create_app(
    player: Player,
    *,
    host: str = "127.0.0.1",
    allowed_hosts: Collection[str] = (),
    assistant: "Assistant | None" = None,
) -> FastAPI:
    """The app of `player`. `host` is the address the server binds to: on a loopback one,
    requests must also name this machine in their Host header (see `security`).
    `allowed_hosts` are more names that the Host may have, as a reverse proxy's: it is not
    authentication. Raises `TypeError` for one `str` instead of a collection, and `ValueError`
    for a name that no Host header can have: with a scheme, a port or a path.

    With an `assistant` (the assistant extra's), the page has a chat with it, on the WebSocket
    `/api/assistant/chat`, and its `api` tool calls this app. It raises `ValueError` unless
    `host` is a loopback address and there are no `allowed_hosts`: the chat spends the user's
    API key and changes the pipeline."""
    allowed = allowed_host_names(allowed_hosts)
    loopback = is_loopback(host)
    if assistant is not None and (not loopback or allowed):
        raise ValueError(
            "The assistant is served only on a loopback address, with no allowed hosts: "
            f"not on {host!r}" + (f" with {sorted(allowed)}" if allowed else "")
        )
    spec = player.describe()
    app = FastAPI(title=spec.name, version=importlib.metadata.version("mixtape"))

    @app.exception_handler(MixTapeError)
    async def mixtape_error(request: Request, exc: MixTapeError) -> JSONResponse:
        status, body = describe_error(exc)
        return JSONResponse(body, status_code=status)

    @app.exception_handler(Exception)
    async def internal_error(request: Request, exc: Exception) -> JSONResponse:
        # JSON as every other error, worded as the WebSocket's; uvicorn logs the traceback
        return JSONResponse(INTERNAL_ERROR, status_code=500, headers=NO_FRAMING)

    @app.middleware("http")
    async def guard(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if (
            problem := check_headers(request.headers, loopback=loopback, allowed_hosts=allowed)
        ) is not None:
            body = {"detail": problem, "code": "forbidden", "hint": None}
            response: Response = JSONResponse(body, status_code=403)
        else:
            response = await call_next(request)
        response.headers.update(NO_FRAMING)
        return response

    @app.get("/", include_in_schema=False)
    async def index() -> HTMLResponse:
        page = importlib.resources.files("mixtape.interfaces.http").joinpath("index.html")
        return HTMLResponse(page.read_text(encoding="utf-8"))  # read each time: easy to edit

    @app.get("/static/{name}", include_in_schema=False)
    async def static(name: str) -> Response:
        if name == "metrics.js":
            return Response(units_script(), media_type="text/javascript")
        if name not in STATIC:
            return PlainTextResponse("Not Found", status_code=404)
        path, media_type = STATIC[name]
        file = importlib.resources.files("mixtape").joinpath(path)
        return Response(file.read_text(encoding="utf-8"), media_type=media_type)

    @app.get("/api/model", responses=error_responses())
    async def model() -> JSONResponse:
        return JSONResponse(player.describe().model_dump(mode="json"))

    @app.get("/api/graph", responses=error_responses())
    async def graph() -> JSONResponse:
        return JSONResponse(player.graph().model_dump(mode="json"))

    @app.get("/api/history", response_model=HistorySpec, responses=error_responses())
    async def history() -> JSONResponse:
        return JSONResponse(player.history.model_dump(mode="json"))

    for command in spec.commands.values():

        def make_route(name: str) -> Callable[[Request], Awaitable[JSONResponse]]:
            async def invoke(request: Request) -> JSONResponse:
                result = await player.invoke(name, **await _json_object(request))
                return JSONResponse({"result": jsonable(result)})

            return invoke

        app.add_api_route(
            f"/api/commands/{command.name}",
            make_route(command.name),
            methods=["POST"],
            response_model=None,
            summary=command.name,
            description=command.description,
            responses={
                **error_responses(404, 409, 422),
                200: {
                    "content": {
                        "application/json": {
                            "schema": {
                                "type": "object",
                                "properties": {"result": command.result or {"type": "null"}},
                            }
                        }
                    }
                },
            },
            openapi_extra={
                "requestBody": {
                    "required": False,
                    "content": {"application/json": {"schema": command.parameters}},
                }
            },
        )

    @app.post("/api/commands/{name}", include_in_schema=False)
    async def invoke_other(name: str, request: Request) -> JSONResponse:
        """A command with no route of its own: one that came with a later element (its action
        signals), or none, which is the player's `Unknown command 'name'`, 404."""
        result = await player.invoke(name, **await _json_object(request))
        return JSONResponse({"result": jsonable(result)})

    def element_spec(key: str) -> ElementSpec:
        elements = player.describe().elements
        if (element := elements.get(key)) is None:
            if key in player.element_keys():
                raise UnknownNameError(
                    f"{key!r} is not exposed",
                    hint=f'expose it: POST /api/commands/expose {{"element": "{key}"}}',
                )
            raise UnknownNameError(f"Unknown element {key!r}", hint=did_you_mean(key, elements))
        return element

    def element_values(element: ElementSpec, names: list[str]) -> dict[str, Any]:
        return read_values(player, {name: element.properties[name].path for name in names})

    # `:path`: an element's name can have a slash, which a client sends as %2F
    # 422 although a read cannot fail so: with a path parameter and no 422 of its own, FastAPI
    # documents its own HTTPValidationError
    @app.get("/api/elements/{el:path}", responses=error_responses(404, 422))
    async def get_element(el: str) -> dict[str, Any]:
        element = element_spec(el)
        return element_values(element, [n for n, p in element.properties.items() if p.readable])

    @app.patch("/api/elements/{el:path}", responses=error_responses(404, 422))
    async def patch_element(el: str, request: Request) -> dict[str, Any]:
        element = element_spec(el)
        values = await _json_object(request)

        def path_of(name: str) -> str:
            if name not in element.properties:
                writable = [n for n, p in element.properties.items() if p.writable]
                raise UnknownNameError(
                    f"Unknown property {name!r} of element {el!r}",
                    hint=did_you_mean(name, writable),
                )
            return element.properties[name].path

        await set_values(player, values, path_of)
        return element_values(element, list(values))

    def property_values(names: list[str]) -> dict[str, Any]:
        return read_values(player, {name: name for name in names})

    @app.get("/api/properties", responses=error_responses())
    async def get_properties() -> dict[str, Any]:
        return property_values([n for n, p in player.describe().properties.items() if p.readable])

    @app.patch("/api/properties", responses=error_responses(404, 422))
    async def patch_properties(request: Request) -> dict[str, Any]:
        values = await _json_object(request)

        def path_of(name: str) -> str:
            if name not in (props := player.describe().properties):
                writable = [n for n, p in props.items() if p.writable]
                raise UnknownNameError(
                    f"Unknown property {name!r}", hint=did_you_mean(name, writable)
                )
            return name

        await set_values(player, values, path_of)
        return property_values(list(values))

    @app.get("/api/schema/ws", responses=error_responses())
    async def schema_ws() -> JSONResponse:
        """The JSON Schema of the messages of the WebSocket `/api/events`, both ways, as
        `mixtape schema ws` prints it."""
        return JSONResponse(ws_schema())

    @app.websocket("/api/events")
    async def events(websocket: WebSocket) -> None:
        await serve_events(websocket, player, loopback=loopback, allowed_hosts=allowed)

    # `:path`: an element's key can have a slash. Not in the schema, as the other WebSockets
    @app.websocket("/api/streams/{el:path}")
    async def streams(websocket: WebSocket, el: str) -> None:
        await serve_stream(websocket, player, el, loopback=loopback, allowed_hosts=allowed)

    @app.get("/api/assistant", include_in_schema=False)
    async def assistant_info() -> JSONResponse:
        """The assistant's model and the changes it can undo: whether the page has a chat. A
        server without one says so with a null model, not a 404, which a browser logs as an
        error on every page."""
        if assistant is None:
            return JSONResponse({"model": None, "changes": 0})
        return JSONResponse({"model": assistant.model, "changes": assistant.changes()})

    if assistant is not None:
        from ..assistant.chat import serve_chat

        assistant.app = app

        @app.websocket("/api/assistant/chat")
        async def chat(websocket: WebSocket) -> None:
            await serve_chat(websocket, assistant, loopback=loopback, allowed_hosts=allowed)

    return app
