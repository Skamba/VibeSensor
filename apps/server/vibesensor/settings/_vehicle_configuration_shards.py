"""Expand a vehicle-configuration shard's defaults and refs into plain rows."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, NotRequired, TypedDict

from pydantic import ConfigDict, TypeAdapter, with_config


@with_config(ConfigDict(extra="forbid"))
class _ShardDefinitions(TypedDict, total=False):
    notes: dict[str, str]
    evidence_ref_sets: dict[str, list[str]]
    tire_setups: dict[str, dict[str, Any]]


@with_config(ConfigDict(extra="forbid"))
class _Shard(TypedDict):
    definitions: NotRequired[_ShardDefinitions]
    defaults: NotRequired[dict[str, Any]]
    configurations: list[dict[str, Any]]


_SHARD_ADAPTER = TypeAdapter(_Shard)

# Each ref: the field it fills in and the definitions it names an entry of.
_REFS = {
    "notes_ref": ("notes", "notes"),
    "note_ref": ("note", "notes"),
    "evidence_refs_ref": ("evidence_refs", "evidence_ref_sets"),
    "default_ref": ("default", "tire_setups"),
}


class ShardRefError(ValueError):
    """Raised when a shard contains an unknown or conflicting ref."""


def expand_shard_payload(data: object) -> list[dict[str, Any]]:
    """The rows of a shard with its defaults filled in and every ref resolved.

    Raises ``pydantic.ValidationError`` for a malformed shard and
    ``ShardRefError`` for a bad ref; both are a ``ValueError``.
    """

    shard = _SHARD_ADAPTER.validate_python(data)
    definitions = shard.get("definitions", {})
    defaults = shard.get("defaults", {})
    return [_resolve_refs({**defaults, **row}, definitions) for row in shard["configurations"]]


def _resolve_refs(value: Any, definitions: Mapping[str, Any]) -> Any:
    if isinstance(value, list):
        return [_resolve_refs(item, definitions) for item in value]
    if not isinstance(value, dict):
        return value
    resolved: dict[str, Any] = {}
    for key, item in value.items():
        if key in _REFS:
            field, kind = _REFS[key]
            if field in value:
                raise ShardRefError(f"{key} conflicts with inline {field}")
            resolved[field] = _definition(definitions, kind, key, item)
        elif key != "setup_ref":
            resolved[key] = _resolve_refs(item, definitions)
    if "setup_ref" in value:
        # The row's own keys win over its tire setup's, inline or by ref.
        setup = _definition(definitions, "tire_setups", "setup_ref", value["setup_ref"])
        return {**setup, **resolved}
    return resolved


def _definition(definitions: Mapping[str, Any], kind: str, ref: str, name: object) -> Any:
    entries = definitions.get(kind, {})
    if not isinstance(name, str) or name not in entries:
        raise ShardRefError(f"unknown {ref} {name!r}")
    return _resolve_refs(entries[name], definitions)
