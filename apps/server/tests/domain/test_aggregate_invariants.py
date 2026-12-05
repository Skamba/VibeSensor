"""Focused invariant tests for aggregate domain objects.

Tests cross-object behaviors:
- TestRun top_causes ⊆ findings invariant
- Finding identity normalisation
"""

from __future__ import annotations

import pytest

from vibesensor.domain.finding import Finding
from vibesensor.domain.finding_types import VibrationSource
from vibesensor.domain.run_capture import RunCapture
from vibesensor.domain.run_suitability import RunSuitability, SuitabilityCheck
from vibesensor.domain.test_run import TestRun

# ── Helpers ──────────────────────────────────────────────────────────────────


def _finding(
    finding_id: str,
    *,
    source: str = "wheel/tire",
    confidence: float = 0.8,
    location: str | None = "front_left",
) -> Finding:
    return Finding(
        finding_id=finding_id,
        suspected_source=VibrationSource(source),
        confidence=confidence,
        strongest_location=location,
    )


# ── Impossible aggregate state tests ────────────────────────────────────────


class TestImpossibleTestRunStates:
    """TestRun __post_init__ must reject impossible field combinations."""

    def test_capture_requires_run_id(self) -> None:
        with pytest.raises(ValueError, match="run_id"):
            RunCapture(run_id="")

    def test_top_causes_with_empty_findings_raises(self) -> None:
        """top_causes present but findings empty → ValueError."""
        tc = _finding("F001")
        with pytest.raises(ValueError, match="top_causes must be drawn from findings"):
            TestRun(
                capture=RunCapture(run_id="r1"),
                findings=(),
                top_causes=(tc,),
            )

    def test_top_causes_not_matching_any_finding_raises(self) -> None:
        """top_causes whose finding_id is not in findings → ValueError."""
        f1 = _finding("F001")
        orphan = _finding("F099", source="driveline", location="center")
        with pytest.raises(ValueError, match="unmatched top causes"):
            TestRun(
                capture=RunCapture(run_id="r1"),
                findings=(f1,),
                top_causes=(orphan,),
            )

    def test_top_causes_subset_of_findings_ok(self) -> None:
        """top_causes that are a strict subset of findings → no error."""
        f1 = _finding("F001")
        f2 = _finding("F002", source="driveline", location="center")
        tr = TestRun(
            capture=RunCapture(run_id="r1"),
            findings=(f1, f2),
            top_causes=(f1,),
        )
        assert tr.top_causes == (f1,)

    def test_empty_top_causes_with_empty_findings_ok(self) -> None:
        """Both empty → valid (no-evidence run)."""
        tr = TestRun(
            capture=RunCapture(run_id="r1"),
            findings=(),
            top_causes=(),
        )
        assert tr.findings == ()
        assert tr.top_causes == ()

    def test_top_cause_matched_by_finding_id_only(self) -> None:
        """top_cause differs in fields but shares finding_id → accepted."""
        f1 = _finding("F001", confidence=0.9)
        tc = _finding("F001", confidence=0.5)  # same id, different confidence
        tr = TestRun(
            capture=RunCapture(run_id="r1"),
            findings=(f1,),
            top_causes=(tc,),
        )
        assert tr.top_causes[0].confidence == 0.5

    def test_multiple_unmatched_top_causes_lists_all(self) -> None:
        """Error message includes all unmatched finding IDs."""
        f_real = _finding("F001")
        orphan_a = _finding("F888")
        orphan_b = _finding("F999", source="engine")
        with pytest.raises(ValueError, match="F888") as exc_info:
            TestRun(
                capture=RunCapture(run_id="r1"),
                findings=(f_real,),
                top_causes=(orphan_a, orphan_b),
            )
        assert "F999" in str(exc_info.value)


class TestImpossibleFindingStates:
    """Finding __post_init__ must reject contradictory field values."""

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
    def test_out_of_range_field_raises(self, field: str, value: float, message: str) -> None:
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
        self,
        confidence: float | None,
        expected: float | None,
    ) -> None:
        f = Finding(finding_id="F001", confidence=confidence)
        assert f.confidence == expected


class TestImpossibleSuitabilityStates:
    """SuitabilityCheck state values and RunSuitability aggregation."""

    def test_arbitrary_state_string_is_explicitly_neutral_downstream(self) -> None:
        """Unknown states remain stored but do not count as pass/warn/fail."""
        c = SuitabilityCheck(check_key="test", state="banana", details=(("stride", 4),))
        suitability = RunSuitability(checks=(c,))

        assert c.state == "banana"
        assert not c.passed
        assert not c.failed
        assert c.details_dict == {"stride": 4}
        assert c.explanation_i18n_ref() == ""
        assert suitability.checks == (c,)
