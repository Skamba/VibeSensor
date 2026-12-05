"""One declarative JSON codec for persisted frozen-dataclass contracts.

Frozen dataclasses that inherit :class:`JsonContract` are their own persisted
JSON shape. Pydantic derives the decoder and encoder from the dataclass field
types, so contracts carry no hand-written ``from_mapping``/``to_json_object``
bodies:

- decoding (``from_mapping``) validates field types in pydantic lax mode
  (unknown keys ignored, missing fields fall back to dataclass defaults) and
  then runs the dataclass ``__post_init__`` invariants;
- encoding (``to_json_object``) omits ``None`` values, so optional fields stay
  absent from persisted JSON; a field whose stored key differs from its name
  carries a pydantic ``Field(alias=...)`` and is read and written under that key.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, ClassVar, Self, cast

from pydantic import ConfigDict, TypeAdapter

from vibesensor.common.json_types import JsonObject

__all__ = ["JsonContract"]


_ADAPTERS: dict[type, TypeAdapter[Any]] = {}


def _adapter(cls: type) -> TypeAdapter[Any]:
    adapter = _ADAPTERS.get(cls)
    if adapter is None:
        adapter = _ADAPTERS[cls] = TypeAdapter(cls)
    return adapter


class JsonContract:
    """Mixin that gives a frozen dataclass its pydantic-derived JSON codec."""

    __slots__ = ()
    __pydantic_config__: ClassVar[ConfigDict] = ConfigDict(extra="ignore")

    def to_json_object(self) -> JsonObject:
        """Encode this contract as a JSON object without ``None`` values."""
        return cast(
            JsonObject,
            _adapter(type(self)).dump_python(self, mode="json", exclude_none=True, by_alias=True),
        )

    @classmethod
    def from_mapping(cls, data: Mapping[str, object]) -> Self:
        """Decode one JSON object; raises ``ValueError`` on invalid payloads."""
        return cast(Self, _adapter(cls).validate_python(data))
