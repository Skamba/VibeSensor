"""Tests for the WS payload JSON Schema export utility."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from vibesensor.cli.ws_schema_export import export_schema
from vibesensor.live.payload_types import LiveWsPayload

if TYPE_CHECKING:
    from pathlib import Path


# ---------------------------------------------------------------------------
# Module-scoped fixtures – call export_schema() once for read-only tests
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def schema_text() -> str:
    """Cached raw output of export_schema()."""
    return export_schema()


@pytest.fixture(scope="module")
def schema_dict(schema_text: str) -> dict[str, object]:
    """Cached parsed schema dict."""
    return json.loads(schema_text)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_export_schema_describes_every_live_ws_payload_field(
    schema_dict: dict[str, object],
) -> None:
    """export_schema() returns the LiveWsPayload object schema with all of its keys."""
    assert schema_dict["title"] == "LiveWsPayload"
    assert schema_dict["type"] == "object"
    properties = schema_dict["properties"]
    assert isinstance(properties, dict)
    assert set(properties) == LiveWsPayload.__required_keys__ | LiveWsPayload.__optional_keys__


def test_export_schema_ends_with_newline(schema_text: str) -> None:
    """Exported schema must end with a trailing newline for POSIX compliance."""
    assert schema_text.endswith("\n")


def test_export_schema_writes_to_file_creating_parent_dirs(tmp_path: Path) -> None:
    """With out_path, the returned schema is also written there, parents created."""
    out = tmp_path / "a" / "b" / "schema.json"
    text = export_schema(out_path=out)
    assert out.read_text(encoding="utf-8") == text
