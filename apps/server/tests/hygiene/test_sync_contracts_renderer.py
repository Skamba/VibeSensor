"""The contract TypeScript renderer must fail loudly on schema shapes it cannot translate,
and must give the UI a route key for every path and method the server serves."""

from __future__ import annotations

import importlib.util
import json
import re
import sys

import pytest

from tests._paths import REPO_ROOT

_SCRIPT = REPO_ROOT / "tools" / "config" / "sync_contracts.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("sync_contracts_for_tests", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


sync_contracts = _load_module()


def test_renders_supported_subset() -> None:
    rendered = sync_contracts.render_schema_types(
        {
            "Row": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "kind": {"enum": ["a", "b"]},
                    "value": {"anyOf": [{"type": "number"}, {"type": "null"}]},
                    "tags": {"type": "array", "items": {"type": "string"}},
                    "extra": {"description": "Free-form payload."},
                },
                "required": ["id", "kind"],
            }
        }
    )

    assert "id: string;" in rendered
    assert 'kind: "a" | "b";' in rendered
    assert "value?: number | null;" in rendered
    assert "tags?: string[];" in rendered
    assert "extra?: unknown;" in rendered


@pytest.mark.parametrize(
    "schema",
    [
        {"oneOf": [{"type": "string"}, {"type": "number"}]},
        {"allOf": [{"$ref": "#/components/schemas/Base"}]},
        {"type": "array", "prefixItems": [{"type": "string"}]},
        {"type": "array", "items": [{"type": "string"}, {"type": "number"}]},
        {"type": "object", "patternProperties": {"^x-": {"type": "string"}}},
        {"type": "integer", "not": {"const": 0}},
        {"format": "date-time"},
    ],
)
def test_rejects_unsupported_schema(schema: dict[str, object]) -> None:
    with pytest.raises(sync_contracts.UnsupportedSchemaError, match="Broken"):
        sync_contracts.render_schema_types(
            {"Broken": {"type": "object", "properties": {"field": schema}}}
        )


def test_renders_one_route_key_per_method_with_sorted_query_names() -> None:
    rendered = sync_contracts.render_route_types(
        {
            "/api/items/{item_id}": {
                "post": {"parameters": [{"name": "item_id", "in": "path"}]},
                "get": {
                    "parameters": [
                        {"name": "item_id", "in": "path"},
                        {"name": "lang", "in": "query"},
                        {"name": "after", "in": "query"},
                    ]
                },
            },
            "/api/health": {"get": {}},
        }
    )

    assert '"GET /api/items/{item_id}": { query: "after" | "lang" };' in rendered
    assert '"POST /api/items/{item_id}": { query: never };' in rendered
    assert '"GET /api/health": { query: never };' in rendered


def test_route_keys_cover_every_served_path_and_method() -> None:
    from vibesensor.cli.http_api_schema_export import export_schema

    paths = json.loads(export_schema())["paths"]
    served = {f"{method.upper()} {path}" for path, ops in paths.items() for method in ops}
    rendered = sync_contracts.render_route_types(paths)

    keys = re.findall(r'^ +"([A-Z]+ /[^"]*)": \{ query: ', rendered, flags=re.MULTILINE)
    assert len(keys) == len(set(keys))
    assert set(keys) == served
