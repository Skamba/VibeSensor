"""A Finding rejects values outside their range."""

from __future__ import annotations

import pytest

from vibesensor.domain.finding import Finding


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        pytest.param("confidence", -0.1, "confidence must be in", id="confidence-below-zero"),
        pytest.param("confidence", 1.01, "confidence must be in", id="confidence-above-one"),
        pytest.param(
            "cruise_fraction", -0.01, "cruise_fraction must be in", id="cruise-below-zero"
        ),
        pytest.param(
            "cruise_fraction", 1.5, "cruise_fraction must be in", id="cruise-above-one"
        ),
        pytest.param(
            "ranking_score", float("nan"), "ranking_score must be finite", id="ranking-nan"
        ),
        pytest.param(
            "ranking_score", float("inf"), "ranking_score must be finite", id="ranking-inf"
        ),
    ],
)
def test_out_of_range_field_raises(field: str, value: float, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        Finding(finding_id="F001", **{field: value})


@pytest.mark.parametrize(
    ("confidence", "expected"),
    [
        pytest.param(0.0, 0.0, id="zero"),
        pytest.param(1.0, 1.0, id="one"),
        pytest.param(None, None, id="none"),
    ],
)
def test_confidence_boundary_cases_ok(
    confidence: float | None,
    expected: float | None,
) -> None:
    f = Finding(finding_id="F001", confidence=confidence)
    assert f.confidence == expected
