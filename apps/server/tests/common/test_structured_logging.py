"""Tests for shared structured logging helpers."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path

import pytest

from vibesensor.common.structured_logging import (
    bind_request_id,
    configure_logging,
    log_extra,
    normalize_request_id,
    reset_request_id,
)


def test_log_extra_includes_bound_request_id() -> None:
    request_id, token = bind_request_id("  client/request-42 \n")
    try:
        extra = log_extra(event="http_request")
    finally:
        reset_request_id(token)

    assert request_id == "client/request-42"
    assert extra["request_id"] == "client/request-42"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        pytest.param("  client/req-1.a:b \n", "client/req-1.a:b", id="stripped"),
        pytest.param("a b!c", "abc", id="disallowed-characters-dropped"),
        pytest.param("x" * 100, "x" * 64, id="truncated-to-64"),
    ],
)
def test_normalize_request_id_sanitizes_the_header(raw: str, expected: str) -> None:
    assert normalize_request_id(raw) == expected


@pytest.mark.parametrize("raw", [None, " \n\t ", "!!!"], ids=["missing", "blank", "all-invalid"])
def test_normalize_request_id_falls_back_to_a_fresh_opaque_id(raw: str | None) -> None:
    first = normalize_request_id(raw)
    assert re.fullmatch(r"[0-9a-f]{32}", first)
    assert normalize_request_id(raw) != first


def test_configure_logging_preserves_non_managed_root_handlers(tmp_path: Path) -> None:
    root_logger = logging.getLogger()
    original_handlers = list(root_logger.handlers)
    original_level = root_logger.level
    probe_handler = logging.NullHandler()
    root_logger.addHandler(probe_handler)
    try:
        configure_logging(tmp_path / "app.log")
        assert probe_handler in root_logger.handlers

        configure_logging(None)
        assert probe_handler in root_logger.handlers
    finally:
        for handler in list(root_logger.handlers):
            root_logger.removeHandler(handler)
            if handler is not probe_handler:
                handler.close()
        for handler in original_handlers:
            root_logger.addHandler(handler)
        root_logger.setLevel(original_level)


def test_configure_logging_console_tracebacks_omit_frame_locals(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Console exception logs use plain tracebacks, never rich locals dumps.

    Rendering every frame's locals (rich's default when importable) runs on
    the event loop and stalled failing HTTP responses for many seconds.
    """
    root_logger = logging.getLogger()
    original_handlers = list(root_logger.handlers)
    original_level = root_logger.level
    try:
        configure_logging(None)
        secret_local = "frame-local-marker-value"
        try:
            raise ValueError("boom")
        except ValueError:
            logging.getLogger("vibesensor.test").exception("request_failed")
        for handler in root_logger.handlers:
            handler.flush()
        del secret_local
    finally:
        for handler in list(root_logger.handlers):
            root_logger.removeHandler(handler)
            handler.close()
        for handler in original_handlers:
            root_logger.addHandler(handler)
        root_logger.setLevel(original_level)

    stderr = capsys.readouterr().err
    assert "request_failed" in stderr
    assert "Traceback (most recent call last):" in stderr
    assert "ValueError: boom" in stderr
    assert "frame-local-marker-value" not in stderr


def test_configure_logging_writes_structured_json_file(tmp_path: Path) -> None:
    root_logger = logging.getLogger()
    original_handlers = list(root_logger.handlers)
    original_level = root_logger.level
    log_path = tmp_path / "app.log"
    try:
        configure_logging(log_path)
        request_id, token = bind_request_id("req-structured")
        try:
            logging.getLogger("vibesensor.test").info(
                "settings_change",
                extra=log_extra(
                    event="settings_change",
                    before={"language": "en"},
                    after={"language": "nl"},
                ),
            )
        finally:
            reset_request_id(token)

        for handler in root_logger.handlers:
            handler.flush()

        payload = json.loads(log_path.read_text(encoding="utf-8").strip().splitlines()[-1])
        assert payload["level"] == "info"
        assert payload["message"] == "settings_change"
        assert payload["event"] == "settings_change"
        assert payload["request_id"] == request_id
        assert payload["logger"] == "vibesensor.test"
        assert payload["before"] == {"language": "en"}
        assert payload["after"] == {"language": "nl"}
        assert "timestamp" in payload
    finally:
        for handler in list(root_logger.handlers):
            root_logger.removeHandler(handler)
            handler.close()
        for handler in original_handlers:
            root_logger.addHandler(handler)
        root_logger.setLevel(original_level)
