"""HTTP error mapping for domain and operational exceptions."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from vibesensor.common.exceptions import (
    AnalysisNotReadyError,
    ConfigurationError,
    ProtocolError,
    RunNotFoundError,
    UpdateError,
    VibeSensorError,
)
from vibesensor.common.json_utils import sanitize_for_json
from vibesensor.common.operational_errors import OperationalError, ServiceUnavailableError

__all__ = ["install_http_exception_handlers", "route_errors_to_http"]

LOGGER = logging.getLogger(__name__)


def _status_code(exc: VibeSensorError | OperationalError) -> int:
    """The HTTP status of one domain or operational failure."""
    match exc:
        case ConfigurationError() | ProtocolError():
            return 400
        case RunNotFoundError():
            return 404
        case AnalysisNotReadyError(status="in_progress" | "active"):
            return 409
        case UpdateError(status="conflict"):
            return 409
        case AnalysisNotReadyError(status="error" | "unavailable"):
            return 422
        case ServiceUnavailableError():
            return 503
        case _:
            return 500


def install_http_exception_handlers(app: FastAPI) -> None:
    """Answer domain, operational and request-validation errors as ``{"detail": ...}`` JSON."""

    async def _failure_handler(_request: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, (VibeSensorError, OperationalError))
        return JSONResponse(status_code=_status_code(exc), content={"detail": str(exc)})

    async def _request_validation_handler(
        _request: Request,
        exc: Exception,
    ) -> JSONResponse:
        assert isinstance(exc, RequestValidationError)
        # FastAPI's own handler echoes each rejected input, and a NaN or
        # Infinity there cannot be written as JSON, nor a lone surrogate as
        # UTF-8: the client got a 500 for input it should hear was invalid.
        detail, _ = sanitize_for_json(jsonable_encoder(exc.errors()))
        return JSONResponse(status_code=422, content={"detail": _utf8_writable(detail)})

    app.add_exception_handler(OperationalError, _failure_handler)
    app.add_exception_handler(VibeSensorError, _failure_handler)
    app.add_exception_handler(RequestValidationError, _request_validation_handler)


def _utf8_writable(value: object) -> object:
    """*value* with every lone surrogate escaped (``\\ud800``), so it encodes as UTF-8."""
    if isinstance(value, str):
        return value.encode("utf-8", "backslashreplace").decode("utf-8")
    if isinstance(value, list):
        return [_utf8_writable(item) for item in value]
    if isinstance(value, dict):
        return {_utf8_writable(key): _utf8_writable(item) for key, item in value.items()}
    return value


@contextmanager
def route_errors_to_http() -> Iterator[None]:
    """Translate the errors a route's services raise into HTTP responses.

    Anything but a domain or operational error, a ``ValueError`` (pydantic's
    ``ValidationError`` among them) included, is logged and answered with a
    sanitized 500: a route that means a ``ValueError`` as a 4xx catches it
    inside this block and raises the ``HTTPException`` itself.
    """

    try:
        yield
    except HTTPException:
        raise
    except (VibeSensorError, OperationalError) as exc:
        raise HTTPException(status_code=_status_code(exc), detail=str(exc)) from exc
    except Exception as exc:
        LOGGER.exception("Unexpected error in a route")
        raise HTTPException(status_code=500, detail="Internal Server Error") from exc
