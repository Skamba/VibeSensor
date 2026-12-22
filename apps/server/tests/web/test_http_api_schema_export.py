"""The HTTP API schema the UI's types are generated from.

``make contract-drift`` compares the types themselves; this holds the one rule
a regenerated contract would silently lose: history payloads stay typed.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from vibesensor.cli.http_api_schema_export import export_schema


def _referenced(schema: object) -> Iterator[str]:
    if isinstance(schema, dict):
        if isinstance(ref := schema.get("$ref"), str):
            yield ref.rsplit("/", 1)[-1]
        schema = list(schema.values())
    if isinstance(schema, list):
        for item in schema:
            yield from _referenced(item)


def _allows_any_key(schema: object) -> bool:
    if isinstance(schema, dict):
        if schema.get("type") == "object" and schema.get("additionalProperties") is True:
            return True
        schema = list(schema.values())
    return isinstance(schema, list) and any(_allows_any_key(item) for item in schema)


@pytest.mark.parametrize(
    "root", ["HistoryListResponse", "HistoryRunResponse", "HistoryInsightsResponse"]
)
def test_history_responses_have_no_untyped_objects(root: str) -> None:
    """A payload that allows any key generates as ``unknown`` and hides a renamed field."""
    schemas = json.loads(export_schema())["components"]["schemas"]
    pending, reached = [root], set()
    while pending:
        name = pending.pop()
        if name not in reached:
            reached.add(name)
            pending.extend(_referenced(schemas[name]))

    assert [name for name in sorted(reached) if _allows_any_key(schemas[name])] == []


def test_export_schema_writes_the_text_it_returns(tmp_path: Path) -> None:
    out = tmp_path / "a" / "schema.json"
    text = export_schema(out_path=out)
    assert out.read_text(encoding="utf-8") == text
