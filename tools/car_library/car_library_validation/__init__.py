"""Plausibility validation for the bundled vehicle library data.

The app does not run these rules at startup; the test suite runs them against
the packaged JSON (see ``tests/settings/test_car_library_validation.py``).
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path

from car_library_validation._rules import (
    CarLibraryValidationIssue,
    validate_duplicates,
    validate_row,
)
from car_library_validation.source_evidence import validate_source_evidence
from vibesensor.domain.vehicle_configuration import VehicleConfiguration

__all__ = [
    "CarLibraryValidationIssue",
    "ensure_valid_vehicle_library",
    "load_car_library_validation_allowlist",
    "validate_vehicle_configurations",
]

_ALLOWLIST_FILE = Path(__file__).resolve().parent / "data" / "allowlist.json"


def ensure_valid_vehicle_library(configs: Sequence[VehicleConfiguration]) -> None:
    """Raise ``ValueError`` listing the issues when a row breaks a rule or cites no source."""

    issues = [
        *validate_vehicle_configurations(configs),
        *validate_source_evidence(configs),
    ]
    if issues:
        lines = [f"Invalid vehicle library: {len(issues)} issue(s)"]
        lines.extend(f"- [{issue.rule}] {issue.message}" for issue in issues)
        raise ValueError("\n".join(lines))


def validate_vehicle_configurations(
    configs: Sequence[VehicleConfiguration],
    *,
    allowlist: Mapping[tuple[str, str], str] | None = None,
) -> tuple[CarLibraryValidationIssue, ...]:
    """Every issue the allowlist (default: the documented one) does not excuse."""

    if allowlist is None:
        allowlist = load_car_library_validation_allowlist()
    issues = [issue for config in configs for issue in validate_row(config)]
    issues.extend(validate_duplicates(configs))
    return tuple(
        issue for issue in issues if (issue.rule, issue.entity) not in allowlist
    )


def load_car_library_validation_allowlist() -> dict[tuple[str, str], str]:
    """The documented exceptions: ``(rule, entity)`` to the reason, which is required."""

    allowlist: dict[tuple[str, str], str] = {}
    for row in json.loads(_ALLOWLIST_FILE.read_text(encoding="utf-8"))["allowances"]:
        key = (row["rule"], row["entity"])
        if key in allowlist or not row["reason"].strip():
            raise ValueError(f"{_ALLOWLIST_FILE}: {key} is repeated or gives no reason")
        allowlist[key] = row["reason"]
    return allowlist
