from __future__ import annotations

import pytest

from vibesensor.updates.runner import sanitize_log_line


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        pytest.param("psk=mysecretpassword123", "psk=***", id="psk"),
        pytest.param("key: verysecret", "key=***", id="key-with-colon"),
        pytest.param("x" * 1000, "x" * 500, id="truncated-to-500"),
        pytest.param(
            "Hotspot restored on attempt 1", "Hotspot restored on attempt 1", id="unchanged"
        ),
    ],
)
def test_sanitize_log_line(line: str, expected: str) -> None:
    assert sanitize_log_line(line) == expected
