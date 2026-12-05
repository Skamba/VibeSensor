"""Reading ``nmcli --terse`` output."""

from __future__ import annotations

__all__ = ["nmcli_terse_fields"]


def nmcli_terse_fields(line: str) -> list[str]:
    """Split one ``nmcli -t`` line into its values.

    Terse mode escapes ``:`` and ``\\`` inside a value with ``\\``, so a colon ends a
    value only when it is not escaped, and ``\\\\`` is one literal backslash.
    """
    fields: list[str] = []
    current: list[str] = []
    chars = iter(line)
    for char in chars:
        if char == "\\":
            current.append(next(chars, "\\"))
        elif char == ":":
            fields.append("".join(current))
            current = []
        else:
            current.append(char)
    fields.append("".join(current))
    return fields
