"""The run's most likely origin: the top finding's location, and how sure that is."""

from __future__ import annotations

from test_support.findings import make_finding

from vibesensor.analysis.likely_origin import most_likely_origin
from vibesensor.domain.location_hotspot import LocationHotspot


def test_an_ambiguous_origin_names_every_candidate_and_its_explanation_is_translatable() -> None:
    top = make_finding(
        strongest_speed_band="80-90 km/h",
        dominant_phase="acceleration",
        location=LocationHotspot(
            strongest_location="front_left",
            ambiguous=True,
            alternative_locations=("front_left", "front_right", "front_right"),
            dominance_ratio=1.05,
        ),
    )

    assert most_likely_origin([top]) == {
        "location": "front_left / front_right",
        "alternative_locations": ["front_right"],
        "suspected_source": "wheel/tire",
        "dominance_ratio": 1.05,
        "weak_spatial_separation": True,
        "speed_band": "80-90 km/h",
        "dominant_phase": "acceleration",
        "explanation": [
            {
                "_i18n_key": "ORIGIN_EXPLANATION_FINDING_1",
                "source": "wheel/tire",
                "speed_band": "80-90 km/h",
                "location": "front_left / front_right",
                "dominance": "1.05x",
            },
            {"_i18n_key": "WEAK_SPATIAL_SEPARATION_INSPECT_NEARBY"},
            {"_i18n_key": "ORIGIN_PHASE_ONSET_NOTE", "phase": "acceleration"},
        ],
    }


def test_a_clear_origin_is_one_location() -> None:
    top = make_finding(
        location=LocationHotspot(
            strongest_location="front_left",
            dominance_ratio=3.0,
            alternative_locations=("rear_left",),
        )
    )

    origin = most_likely_origin([top])

    assert origin["location"] == "front_left"
    assert origin["alternative_locations"] == ["rear_left"]
    assert origin["weak_spatial_separation"] is False


def test_the_lead_a_clear_origin_needs_grows_with_the_locations() -> None:
    def weak(dominance_ratio: float, location_count: int) -> bool:
        location = LocationHotspot(
            strongest_location="front_left",
            dominance_ratio=dominance_ratio,
            location_count=location_count,
        )
        return most_likely_origin([make_finding(location=location)])["weak_spatial_separation"]

    assert weak(1.3, 2) is False
    assert weak(1.3, 3) is True


def test_a_second_finding_elsewhere_is_a_candidate_only_when_nearly_as_sure() -> None:
    top = make_finding(confidence=0.8, strongest_location="front_left")

    def location(confidence: float, elsewhere: str) -> str:
        second = make_finding(confidence=confidence, strongest_location=elsewhere)
        return most_likely_origin([top, second])["location"]

    assert location(0.6, "rear_right") == "front_left / rear_right"
    assert location(0.3, "rear_right") == "front_left"
    assert location(0.75, "front_left") == "front_left"


def test_without_a_ranked_finding_the_origin_is_unknown() -> None:
    origin = most_likely_origin([])

    assert origin["location"] == "unknown"
    assert origin["weak_spatial_separation"] is True
    assert origin["explanation"] == {"_i18n_key": "ORIGIN_NO_RANKED_FINDING_AVAILABLE"}
