"""HTTP error mapping for domain and operational exceptions."""

from __future__ import annotations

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

__all__ = [
    "http_exception_for_operational_error",
    "http_status_for_analysis_not_ready_error",
    "http_exception_for_value_error",
    "http_exception_for_vibesensor_error",
    "install_http_exception_handlers",
    "http_status_for_operational_error",
    "route_errors_to_http",
]

_UNEXPECTED_ROUTE_ERROR_DETAIL = "Internal Server Error"


def http_status_for_operational_error(exc: OperationalError) -> int:
    """Return the HTTP status code for one operational failure."""

    if isinstance(exc, ServiceUnavailableError):
        return 503
    return 500


def http_exception_for_operational_error(exc: OperationalError) -> HTTPException:
    """Convert one operational failure into an HTTPException."""

    return HTTPException(
        status_code=http_status_for_operational_error(exc),
        detail=str(exc),
    )


def http_status_for_analysis_not_ready_error(exc: AnalysisNotReadyError) -> int:
    """Return the HTTP status code for one analysis-readiness failure."""

    if exc.status in {"in_progress", "active"}:
        return 409
    if exc.status in {"error", "unavailable"}:
        return 422
    return 500


def http_exception_for_vibesensor_error(exc: VibeSensorError) -> HTTPException:
    """Convert one domain/runtime error into an HTTPException."""

    if isinstance(exc, RunNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, AnalysisNotReadyError):
        return HTTPException(
            status_code=http_status_for_analysis_not_ready_error(exc),
            detail=str(exc),
        )
    if isinstance(exc, (ConfigurationError, ProtocolError)):
        return HTTPException(status_code=400, detail=str(exc))
    if isinstance(exc, UpdateError):
        status_code = 409 if exc.status == "conflict" else 500
        return HTTPException(status_code=status_code, detail=str(exc))
    return HTTPException(status_code=500, detail=str(exc))


def http_exception_for_value_error(
    exc: ValueError,
    *,
    status_code: int,
) -> HTTPException:
    """Convert one explicitly handled request-validation ValueError into HTTP."""
    return HTTPException(status_code=status_code, detail=str(exc))


def _json_response_for_http_exception(exc: HTTPException) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


def install_http_exception_handlers(app: FastAPI) -> None:
    """Install explicit HTTP exception handlers at the FastAPI boundary."""

    async def _operational_handler(
        _request: Request,
        exc: Exception,
    ) -> JSONResponse:
        if not isinstance(exc, OperationalError):
            raise TypeError(f"Expected OperationalError handler input, got {type(exc).__name__}")
        return _json_response_for_http_exception(http_exception_for_operational_error(exc))

    async def _domain_handler(
        _request: Request,
        exc: Exception,
    ) -> JSONResponse:
        if not isinstance(exc, VibeSensorError):
            raise TypeError(f"Expected VibeSensorError handler input, got {type(exc).__name__}")
        return _json_response_for_http_exception(http_exception_for_vibesensor_error(exc))

    async def _request_validation_handler(
        _request: Request,
        exc: Exception,
    ) -> JSONResponse:
        if not isinstance(exc, RequestValidationError):
            raise TypeError(f"Expected RequestValidationError input, got {type(exc).__name__}")
        # FastAPI's own handler echoes each rejected input, and a NaN or
        # Infinity there cannot be written as JSON, nor a lone surrogate as
        # UTF-8: the client got a 500 for input it should hear was invalid.
        detail, _ = sanitize_for_json(jsonable_encoder(exc.errors()))
        return JSONResponse(status_code=422, content={"detail": _utf8_writable(detail)})

    app.add_exception_handler(OperationalError, _operational_handler)
    app.add_exception_handler(VibeSensorError, _domain_handler)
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
    """Translate route-facing domain and operational errors into HTTP responses.

    Anything else, a ``ValueError`` (pydantic's ``ValidationError`` among them)
    included, is a sanitized 500: a route that means a ``ValueError`` as a 4xx
    catches it inside this block with ``http_exception_for_value_error``.
    """

    try:
        yield
    except VibeSensorError as exc:
        raise http_exception_for_vibesensor_error(exc) from exc
    except OperationalError as exc:
        raise http_exception_for_operational_error(exc) from exc
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=_UNEXPECTED_ROUTE_ERROR_DETAIL) from exc
