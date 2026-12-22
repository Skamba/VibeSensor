from __future__ import annotations

import pytest

from vibesensor.domain.finding import Finding
from vibesensor.domain.finding_types import FindingKind, VibrationSource


class TestFindingEnrichments:
    @pytest.mark.parametrize(
        ("confidence", "expected"),
        [
            pytest.param(0.75, 0.75, id="explicit-confidence"),
            pytest.param(None, 0.0, id="missing-confidence"),
        ],
    )
    def test_effective_confidence_cases(
        self,
        confidence: float | None,
        expected: float,
    ) -> None:
        finding = Finding(confidence=confidence)
        assert finding.effective_confidence == expected

    @pytest.mark.parametrize(
        ("finding", "expected"),
        [
            pytest.param(
                Finding(suspected_source=VibrationSource.WHEEL_TIRE),
                True,
                id="known-source",
            ),
            pytest.param(
                Finding(suspected_source=VibrationSource.UNKNOWN),
                False,
                id="placeholder-no-location",
            ),
            pytest.param(
                Finding(
                    suspected_source=VibrationSource.UNKNOWN, strongest_location="front_left_wheel"
                ),
                True,
                id="placeholder-with-location",
            ),
            pytest.param(
                Finding(suspected_source=VibrationSource.UNKNOWN_RESONANCE),
                False,
                id="unknown-resonance",
            ),
        ],
    )
    def test_is_actionable_cases(self, finding: Finding, expected: bool) -> None:
        assert finding.is_actionable is expected

    @pytest.mark.parametrize(
        ("finding", "expected"),
        [
            pytest.param(
                Finding(confidence=0.5, severity="diagnostic"),
                True,
                id="diagnostic",
            ),
            pytest.param(
                Finding(confidence=0.1, severity="diagnostic"),
                False,
                id="low-confidence",
            ),
            # Surfacing starts at 0.25 (docs/metrics.md "Score thresholds").
            pytest.param(
                Finding(confidence=0.25, severity="diagnostic"),
                True,
                id="at-the-surfacing-threshold",
            ),
            pytest.param(
                Finding(confidence=0.24, severity="diagnostic"),
                False,
                id="just-under-the-surfacing-threshold",
            ),
            pytest.param(
                Finding(kind=FindingKind.REFERENCE, confidence=0.9),
                False,
                id="reference",
            ),
            pytest.param(
                Finding(kind=FindingKind.INFORMATIONAL, confidence=0.8),
                False,
                id="informational",
            ),
        ],
    )
    def test_should_surface_cases(self, finding: Finding, expected: bool) -> None:
        assert finding.should_surface is expected

    def test_rank_key_quantised(self) -> None:
        f1 = Finding(confidence=0.751, ranking_score=1.0)
        f2 = Finding(confidence=0.759, ranking_score=1.0)
        assert f1.rank_key == f2.rank_key

    def test_rank_key_different_scores(self) -> None:
        f1 = Finding(confidence=0.5, ranking_score=2.0)
        f2 = Finding(confidence=0.5, ranking_score=1.0)
        assert f1.rank_key > f2.rank_key
