"""How the errors of a player become HTTP statuses and WebSocket error replies."""

from typing import Any

from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field
from pydantic.json_schema import SkipJsonSchema

from ..encoding import jsonable
from ...exceptions import (
    CommandError,
    InvalidValueError,
    MixTapeError,
    NotReadableError,
    NotWritableError,
    PlayerPipelineError,
    PlayerSetStateError,
    UnknownNameError,
)


INTERNAL_ERROR: dict[str, Any] = {"detail": "Internal error", "code": "internal", "hint": None}
"""The body of an error that is not the player's, a bug: its message is in the server's log."""


class ErrorBody(BaseModel):
    """The JSON body of every error response. `detail` says what went wrong, `code` is a stable
    name for it, and `hint` suggests a fix."""

    detail: str = Field(description="What went wrong, in a sentence")
    code: str = Field(
        description="A stable name of the kind of error: `unknown_name`, `invalid_value`, "
        "`forbidden`, …"
    )
    hint: str | None = Field(
        description="The close names of an unknown name (`did you mean`), else null"
    )
    errors: list[dict[str, Any]] | SkipJsonSchema[None] = Field(
        default=None,
        description="Only for an invalid value: what is wrong with each, as pydantic reports it",
    )


ERROR_DESCRIPTIONS = {
    403: "The Host or Origin header is not accepted",
    404: "An unknown name",
    409: "The player cannot do it now",
    422: "An invalid value",
    500: "An internal error",
}


def error_responses(*statuses: int) -> dict[int | str, dict[str, Any]]:
    """The OpenAPI `responses` of a route that can fail with `statuses`, besides the 403 of
    the Host check and the 500 of a bug that any route can have."""
    return {
        status: {"model": ErrorBody, "description": ERROR_DESCRIPTIONS[status]}
        for status in sorted({403, 500, *statuses})
    }


def describe_error(exc: MixTapeError) -> tuple[int, dict[str, Any]]:
    """The status and JSON body of an error: `detail`, its `code` and `hint` (the close names
    of an unknown one, else null), and `errors` for an invalid value."""
    if isinstance(exc, UnknownNameError):
        status = 404
    elif isinstance(exc, InvalidValueError | NotWritableError | NotReadableError):
        status = 422
    elif isinstance(exc, CommandError | PlayerSetStateError):
        status = 409
    else:
        status = 500
    if isinstance(exc, PlayerPipelineError):
        body: dict[str, Any] = {"detail": f"{exc.source}: {exc.message}"}
    else:
        body = {"detail": str(exc)}
    if isinstance(exc, InvalidValueError):
        # the input of an error can be a NaN or an infinity, which JSON has not
        body["errors"] = jsonable(jsonable_encoder(exc.errors))
    body["code"] = exc.code
    body["hint"] = exc.hint if isinstance(exc, UnknownNameError) else None
    return status, body
