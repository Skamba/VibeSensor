"""Turn the hotspot script's diagnostic files into update issues."""

from __future__ import annotations

import logging
from pathlib import Path

from vibesensor.updates.models import UpdateIssue

LOGGER = logging.getLogger(__name__)

_FAILURE_MARKERS = ("failed", "error", "timeout")
_WIFI_DIAG_DIR = "/var/log/wifi"
_HOTSPOT_LOG_LINES = 100
_MAX_HOTSPOT_LOG_ISSUES = 5


def parse_wifi_diagnostics(log_dir: str = _WIFI_DIAG_DIR) -> list[UpdateIssue]:
    """Return the failures named in the hotspot summary and at the end of its log."""

    root = Path(log_dir)
    summary_failures = [
        line.strip()
        for line in _read_lines(root / "summary.txt")
        if line.strip().lower().startswith("status=") and _names_a_failure(line)
    ]
    log_failures = [
        line
        for line in _read_lines(root / "hotspot.log")[-_HOTSPOT_LOG_LINES:]
        if _names_a_failure(line)
    ]
    return [
        UpdateIssue("diagnostics", message, line)
        for message, lines in (
            ("Hotspot summary reports failure", summary_failures),
            ("Hotspot log issue", log_failures[:_MAX_HOTSPOT_LOG_ISSUES]),
        )
        for line in lines
    ]


def _names_a_failure(line: str) -> bool:
    return any(marker in line.lower() for marker in _FAILURE_MARKERS)


def _read_lines(path: Path) -> list[str]:
    try:
        return path.read_text(encoding="utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        return []
    except OSError:
        LOGGER.debug("Unable to read Wi-Fi diagnostics from %s", path, exc_info=True)
        return []
