"""Findings ranked and numbered; top causes per source (one per wheel corner) after drop-off."""

from __future__ import annotations

import pytest
from test_support.findings import make_finding_payload

from vibesensor.analysis.felt_ranking import rank_by_felt
from vibesensor.analysis.findings import finalize_findings
from vibesensor.analysis.run_analysis import _final_top_causes
from vibesensor.analysis.top_cause_selection import group_findings_by_source, select_top_causes
from vibesensor.domain.finding import Finding
from vibesensor.domain.finding_types import VibrationSource
from vibesensor.summary.finding_fields import finding_from_payload


class TestSelectTopCauses:
    """Direct unit tests for select_top_causes grouping and drop-off."""

    @staticmethod
    def _to_domain(*payloads: dict[str, object]) -> tuple[Finding, ...]:
        return tuple(finding_from_payload(p) for p in payloads)

    @pytest.mark.parametrize(
        ("findings", "max_causes", "expected_ids", "expected_first_signatures"),
        [
            pytest.param(
                (
                    make_finding_payload(
                        finding_id="F_WHEEL",
                        suspected_source="wheel/tire",
                        confidence=0.90,
                    ),
                    make_finding_payload(
                        finding_id="F_DRIVELINE",
                        suspected_source="driveline",
                        confidence=0.85,
                    ),
                    make_finding_payload(
                        finding_id="F_ENGINE",
                        suspected_source="engine",
                        confidence=0.80,
                    ),
                    make_finding_payload(
                        finding_id="F_BODY",
                        suspected_source="body resonance",
                        confidence=0.75,
                    ),
                ),
                2,
                ("F_WHEEL", "F_DRIVELINE"),
                None,
                id="max-causes-limit",
            ),
            pytest.param(
                (
                    make_finding_payload(
                        finding_id="F_WHEEL_BEST",
                        suspected_source="wheel/tire",
                        confidence=0.90,
                        frequency_hz_or_order="2x wheel order",
                    ),
                    make_finding_payload(
                        finding_id="F_WHEEL_WEAKER",
                        suspected_source="wheel/tire",
                        confidence=0.60,
                        frequency_hz_or_order="1x wheel order",
                    ),
                    make_finding_payload(
                        finding_id="F_ENGINE",
                        suspected_source="engine",
                        confidence=0.80,
                    ),
                ),
                3,
                ("F_WHEEL_BEST", "F_ENGINE"),
                ("2x wheel order", "1x wheel order"),
                id="best-per-source-group",
            ),
            pytest.param(
                (
                    make_finding_payload(
                        finding_id="F_TOP",
                        suspected_source="wheel/tire",
                        confidence=0.90,
                    ),
                    make_finding_payload(
                        finding_id="F_CLOSE",
                        suspected_source="engine",
                        confidence=0.79,
                    ),
                    make_finding_payload(
                        finding_id="F_BELOW",
                        suspected_source="body resonance",
                        confidence=0.60,
                    ),
                ),
                3,
                ("F_TOP", "F_CLOSE"),
                None,
                id="drop-off-threshold",
            ),
            pytest.param(
                (
                    make_finding_payload(
                        finding_id="F_WHEEL",
                        suspected_source="wheel/tire",
                        confidence=0.80,
                        strongest_location="front-left wheel",
                    ),
                    make_finding_payload(
                        finding_id="F_ENGINE",
                        suspected_source="engine",
                        confidence=0.80,
                    ),
                    make_finding_payload(
                        finding_id="F_DRIVELINE",
                        suspected_source="driveline",
                        confidence=0.50,
                    ),
                ),
                2,
                ("F_WHEEL", "F_ENGINE"),
                None,
                id="equal-score-keeps-source-order",
            ),
        ],
    )
    def test_select_top_causes_selection_cases(
        self,
        findings: tuple[dict[str, object], ...],
        max_causes: int,
        expected_ids: tuple[str, ...],
        expected_first_signatures: tuple[str, ...] | None,
    ) -> None:
        domain_findings = select_top_causes(
            self._to_domain(*findings),
            max_causes=max_causes,
        )
        assert tuple(finding.finding_id for finding in domain_findings) == expected_ids
        if expected_first_signatures is not None:
            assert domain_findings[0].signature_labels == expected_first_signatures
            assert domain_findings[0].confidence == pytest.approx(0.90)
            assert domain_findings[0].suspected_source is VibrationSource.WHEEL_TIRE


def test_group_findings_by_source_keeps_tied_wheel_locations_separate_in_input_order() -> None:
    findings = tuple(
        finding_from_payload(payload)
        for payload in [
            make_finding_payload(
                finding_id="F_FRONT_LEFT",
                suspected_source="wheel/tire",
                confidence=0.62,
                strongest_location="front-left wheel",
            ),
            make_finding_payload(
                finding_id="F_FRONT_RIGHT",
                suspected_source="wheel/tire",
                confidence=0.62,
                strongest_location="front-right wheel",
            ),
            make_finding_payload(
                finding_id="F_ENGINE",
                suspected_source="engine",
                confidence=0.50,
            ),
        ]
    )

    grouped = group_findings_by_source(findings)

    assert [rep.finding_id for _score, rep in grouped] == [
        "F_FRONT_LEFT",
        "F_FRONT_RIGHT",
        "F_ENGINE",
    ]


def _cause(
    finding_id: str, source: VibrationSource, confidence: float, cruise: float, order: str = ""
) -> Finding:
    return Finding(
        finding_id=finding_id,
        suspected_source=source,
        confidence=confidence,
        cruise_fraction=cruise,
        order=order,
        strongest_location="Front Left Wheel" if source is VibrationSource.WHEEL_TIRE else None,
    )


def test_a_cause_heard_while_cruising_ranks_over_one_heard_only_while_the_speed_changed() -> None:
    # Phase-adjusted: 0.80 x 0.85 = 0.68 against 0.76 x 1.0.
    engine = _cause("F_ENGINE", VibrationSource.ENGINE, 0.80, cruise=0.0)
    wheel = _cause("F_WHEEL", VibrationSource.WHEEL_TIRE, 0.76, cruise=1.0)

    assert select_top_causes((engine, wheel)) == (wheel, engine)


def test_the_drop_off_is_measured_on_the_phase_adjusted_score() -> None:
    # 0.80 x 0.85 = 0.68 is 27 points under 0.95: past the 15-point drop-off,
    # where its confidence alone (80 against 95) would just make it.
    wheel = _cause("F_WHEEL", VibrationSource.WHEEL_TIRE, 0.95, cruise=1.0)
    engine = _cause("F_ENGINE", VibrationSource.ENGINE, 0.80, cruise=0.0)

    assert select_top_causes((wheel, engine)) == (wheel,)


def test_a_source_is_represented_by_its_order_heard_while_cruising() -> None:
    first = _cause("F_T1", VibrationSource.WHEEL_TIRE, 0.60, cruise=1.0, order="1x wheel")
    second = _cause("F_T2", VibrationSource.WHEEL_TIRE, 0.65, cruise=0.0, order="2x wheel")

    (representative,) = select_top_causes((second, first))

    assert representative.finding_id == "F_T1"
    assert representative.signature_labels == ("1x wheel", "2x wheel")


def test_the_top_causes_keep_the_selection_ranking_not_the_findings_order() -> None:
    # Findings are listed by confidence (``build_findings``); the top causes
    # keep their phase-adjusted ranking ("Top-cause selection",
    # docs/analysis_pipeline.md), which rank_by_felt keeps without a cabin sensor.
    engine = _cause("F_ENGINE", VibrationSource.ENGINE, 0.80, cruise=0.0)
    wheel = _cause("F_WHEEL", VibrationSource.WHEEL_TIRE, 0.76, cruise=1.0)
    findings = (engine, wheel)

    top_causes = _final_top_causes(findings, select_top_causes(findings))

    assert [cause.finding_id for cause in top_causes] == ["F_WHEEL", "F_ENGINE"]
    assert rank_by_felt(top_causes, findings) == top_causes


def test_findings_are_listed_by_kind_then_rank_and_numbered_without_the_references() -> None:
    reference = Finding(finding_id="REF_SPEED", confidence=None)
    weaker = Finding(finding_id="weak", confidence=0.40, severity="")
    stronger = Finding(finding_id="strong", confidence=0.80, severity="")
    info = Finding(finding_id="note", confidence=0.90, severity="info")

    finalized = finalize_findings((info, weaker, reference, stronger))

    assert [finding.finding_id for finding in finalized] == ["REF_SPEED", "F001", "F002", "F003"]
    assert [finding.confidence for finding in finalized] == [None, 0.80, 0.40, 0.90]
