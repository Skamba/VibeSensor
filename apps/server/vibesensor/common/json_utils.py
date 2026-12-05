"""Shared JSON sanitisation, payload projection, merging, and coercion utilities.

Provides numpy-aware non-finite-float sanitisation and recursive
dict-merge used across config loading, WebSocket hub, and history.
"""

from __future__ import annotations

import json
import logging
import math
from typing import cast

import msgspec

from vibesensor.common.json_types import (
    JsonObject,
    JsonSchemaObject,
    JsonSchemaValue,
    JsonValue,
    is_json_object,
)
from vibesensor.domain._numeric import coerce_float

__all__ = [
    "as_float_or_none",
    "as_int_or_none",
    "deep_merge",
    "i18n_ref",
    "json_text_dumps",
    "payload_object_from_json",
    "payload_value_from_json",
    "safe_json_dumps",
    "safe_json_loads",
    "sanitize_for_json",
]


def as_float_or_none(value: object) -> float | None:
    """Return *value* as a finite float, or ``None`` for non-numeric / non-finite input."""
    if type(value) is float:
        # The common case (decoded JSON, typed rows), checked first: it runs per field per row.
        return value if math.isfinite(value) else None
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        out = coerce_float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(out):
        return None
    return out


def as_int_or_none(value: object) -> int | None:
    """Return *value* as a rounded int, or ``None`` for non-numeric / non-finite input."""
    out = as_float_or_none(value)
    if out is None:
        return None
    return round(out)


def payload_value_from_json(value: JsonValue | None) -> JsonSchemaValue:
    """Project recursive JSON into the bounded schema-safe payload JSON shape."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, list):
        return cast(JsonSchemaValue, [payload_value_from_json(item) for item in value])
    return cast(JsonSchemaValue, payload_object_from_json(value))


def payload_object_from_json(value: JsonObject) -> JsonSchemaObject:
    """Project a JSON object into the bounded schema-safe payload object shape."""
    return cast(
        JsonSchemaObject,
        {key: payload_value_from_json(item) for key, item in value.items()},
    )


LOGGER = logging.getLogger(__name__)


_JSON_ENCODER = msgspec.json.Encoder()
_SORTED_JSON_ENCODER = msgspec.json.Encoder(order="sorted")


def _numpy_as_python(value: object) -> object:
    """``enc_hook`` for :func:`safe_json_dumps`: numpy arrays and scalars as Python values."""
    if hasattr(value, "tolist") and hasattr(value, "ndim"):
        return value.tolist()
    if hasattr(value, "item"):
        return value.item()
    raise NotImplementedError


_SAFE_JSON_ENCODER = msgspec.json.Encoder(enc_hook=_numpy_as_python)


def json_text_dumps(
    value: object,
    *,
    sort_keys: bool = False,
    indent: int | None = None,
) -> str:
    """Serialize a JSON-safe value with ``msgspec`` and return UTF-8 text.

    Output is compact (or 2-space indented) UTF-8 without ASCII escaping, and
    non-finite floats encode as ``null``.
    """

    if indent is not None and indent != 2:
        msg = "json_text_dumps only supports indent=None or indent=2"
        raise ValueError(msg)
    encoded = (_SORTED_JSON_ENCODER if sort_keys else _JSON_ENCODER).encode(value)
    if indent is not None:
        encoded = msgspec.json.format(encoded, indent=indent)
    return encoded.decode("utf-8")


def sanitize_for_json(obj: object, *, _max_depth: int = 128) -> tuple[object, bool]:
    """Recursively replace non-finite floats (NaN, Inf, -Inf) with ``None``.

    Numpy arrays are converted to Python lists and numpy scalars to native
    Python types so the result is always plain-Python and serialisable with
    ``json.dumps(allow_nan=False)``.

    Returns the sanitised object and a boolean flag indicating whether any
    non-finite value was encountered.
    """
    found_non_finite = False
    _isfinite = math.isfinite  # local binding avoids module lookup per call

    def _walk(v: object, depth: int = 0) -> object:
        nonlocal found_non_finite
        if depth > _max_depth:
            LOGGER.warning(
                "sanitize_for_json: nesting depth %d exceeded limit %d; truncating to None",
                depth,
                _max_depth,
            )
            return None
        # Fast path: common leaf types that never need sanitisation.
        # Intentional type() identity checks (not isinstance): these are exact
        # native Python types with no relevant subclasses in our payloads, and
        # skipping isinstance() avoids its hasattr/MRO probes on the hot path.
        t = type(v)
        if t is int or t is str or t is bool or v is None:
            return v
        # Numpy array -> Python list (check ndim to distinguish from scalars).
        if hasattr(v, "tolist") and hasattr(v, "ndim"):
            v = v.tolist()
            t = type(v)
        # Numpy scalar -> native Python type via .item().
        elif hasattr(v, "item"):
            v = v.item()
            t = type(v)
        if t is float:
            if _isfinite(cast(float, v)):
                return v
            found_non_finite = True
            return None
        if isinstance(v, dict):
            return {k: _walk(val, depth + 1) for k, val in v.items()}
        if isinstance(v, (list, tuple)):
            return [_walk(item, depth + 1) for item in v]
        return v

    cleaned = _walk(obj)
    return cleaned, found_non_finite


def safe_json_dumps(value: object) -> str:
    """Serialise *value* to compact JSON text, numpy values and non-finite floats included.

    The text :func:`json_text_dumps` writes for ``sanitize_for_json(value)``:
    numpy arrays and scalars encode as their Python values and non-finite
    floats as ``null``, without first copying *value* (a long drive's
    analysis is millions of values).
    """
    return _SAFE_JSON_ENCODER.encode(value).decode("utf-8")


def safe_json_loads(value: str | None, *, context: str) -> JsonValue | None:
    """Deserialise a JSON string, returning ``None`` on empty/invalid input.

    Logs a warning (with traceback) instead of raising on malformed JSON,
    making it safe for reading persisted data that may have been corrupted.

    *context* is included in the warning message to identify the source::

        safe_json_loads(raw, context="run abc123 metadata")
    """
    if not value:
        return None
    try:
        # msgspec reads strict JSON about 3x faster; stdlib json still reads the
        # rest (NaN/Infinity tokens) and reports malformed text.
        result: JsonValue = msgspec.json.decode(value)
        return result
    except msgspec.DecodeError:
        pass
    try:
        result = json.loads(value)
        return result
    except json.JSONDecodeError:
        LOGGER.warning("Skipping invalid JSON payload while reading %s", context, exc_info=True)
        return None


def deep_merge(base: JsonObject, override: JsonObject) -> JsonObject:
    """Recursively merge *override* into *base* (new dict, no mutation).

    - Nested dicts are merged recursively.
    - ``None`` overrides for existing dict sections are logged and skipped
      (YAML ``key:`` with no value produces ``None``).
    - Scalar/list values in *override* replace the *base* value.
    """
    merged: JsonObject = dict(base)
    for key, value in override.items():
        existing = merged.get(key)
        if is_json_object(value) and is_json_object(existing):
            merged[key] = deep_merge(existing, value)
        elif value is None and is_json_object(existing):
            LOGGER.warning(
                "Config key %r is null; keeping default section. "
                "Did you mean to leave the section empty?",
                key,
            )
        else:
            merged[key] = value
    return merged


def i18n_ref(key: str, **params: JsonValue) -> JsonObject:
    """Build a language-neutral i18n reference dict."""
    ref: JsonObject = {"_i18n_key": key}
    if params:
        ref.update(params)
    return ref
