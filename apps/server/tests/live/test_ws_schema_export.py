"""The WebSocket payload schema the UI's types are generated from."""

from __future__ import annotations

import json
from pathlib import Path

from vibesensor.cli.ws_schema_export import export_schema
from vibesensor.live.payload_types import LiveWsPayload


def test_export_schema_describes_every_live_ws_payload_field(tmp_path: Path) -> None:
    out = tmp_path / "a" / "schema.json"
    text = export_schema(out_path=out)
    schema = json.loads(text)

    assert out.read_text(encoding="utf-8") == text
    assert schema["title"] == "LiveWsPayload"
    assert set(schema["properties"]) == (
        LiveWsPayload.__required_keys__ | LiveWsPayload.__optional_keys__
    )
