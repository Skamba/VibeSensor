"""Tests for the HTTP route error boundary."""

from __future__ import annotations

from collections.abc import Callable

import pytest
from fastapi import HTTPException

from vibesensor.common.exceptions import (
    AnalysisNotReadyError,
    ConfigurationError,
    ProtocolError,
    UpdateError,
    VibeSensorError,
)
from vibesensor.common.operational_errors import OperationalError, ServiceUnavailableError
from vibesensor.web.error_boundary import route_errors_to_http


@pytest.mark.parametrize(
    ("error_factory", "expected_status_code"),
    [
        (lambda: ConfigurationError("bad config"), 400),
        (lambda: ProtocolError("bad packet"), 400),
        (lambda: UpdateError("busy", status="conflict"), 409),
        (lambda: ServiceUnavailableError("service down"), 503),
        (lambda: VibeSensorError("generic domain error"), 500),
        (lambda: OperationalError("operational failure"), 500),
        (lambda: AnalysisNotReadyError("wait", status="in_progress"), 409),
        (lambda: AnalysisNotReadyError("wait", status="active"), 409),
        (lambda: AnalysisNotReadyError("failed", status="error"), 422),
        (lambda: AnalysisNotReadyError("missing", status="unavailable"), 422),
        (lambda: AnalysisNotReadyError("odd", status="unexpected"), 500),
    ],
)
def test_route_error_boundary_maps_known_errors(
    error_factory: Callable[[], Exception],
    expected_status_code: int,
) -> None:
    with pytest.raises(HTTPException) as exc_info:
        with route_errors_to_http():
            raise error_factory()

    assert exc_info.value.status_code == expected_status_code


def test_an_unexpected_error_is_a_sanitized_500_whose_traceback_is_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with pytest.raises(HTTPException) as exc_info:
        with route_errors_to_http():
            raise ValueError("internal detail")

    assert (exc_info.value.status_code, exc_info.value.detail) == (500, "Internal Server Error")
    assert "ValueError: internal detail" in caplog.text
