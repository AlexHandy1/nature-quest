import json
import logging

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.requests import ClientDisconnect

from services.logging_client import log_narration_outcome, log_query_outcome

INVALID_REQUEST_MESSAGE = (
    "Something about that request wasn't valid — try redrawing your area or rephrasing your search."
)
INTERNAL_ERROR_MESSAGE = "Something went wrong on our side — please try again in a moment."

logger = logging.getLogger(__name__)


def _as_dict(body: object) -> dict:
    return body if isinstance(body, dict) else {}


async def _read_body_safely(request: Request) -> dict:
    try:
        return _as_dict(json.loads(await request.body()))
    except (ValueError, RuntimeError, ClientDisconnect):
        # Invalid JSON/encoding, a stream the route already consumed, or a
        # client that went away - none of which may break the error response.
        return {}


def _log_outcome(request: Request, outcome: str, body: dict) -> None:
    if request.url.path == "/api/narrate":
        log_narration_outcome(outcome, distinct_id=body.get("distinctId"))
    elif request.url.path == "/api/query":
        log_query_outcome(body.get("query"), outcome, distinct_id=body.get("distinctId"))


async def handle_request_validation_error(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    # Fixed user-facing copy only - validator internals and the submitted
    # payload never go back in the response.
    _log_outcome(request, "invalid_request", _as_dict(exc.body))
    return JSONResponse(
        status_code=422,
        content={"error": "invalid_request", "message": INVALID_REQUEST_MESSAGE},
    )


async def handle_unhandled_exception(request: Request, exc: Exception) -> JSONResponse:
    logger.error("unhandled_exception", extra={"path": request.url.path}, exc_info=exc)
    _log_outcome(request, "internal_error", await _read_body_safely(request))
    return JSONResponse(
        status_code=500,
        content={"error": "internal_error", "message": INTERNAL_ERROR_MESSAGE},
    )
