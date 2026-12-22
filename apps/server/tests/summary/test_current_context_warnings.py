"""The warning History adds when the active car's settings differ from the run's."""

from __future__ import annotations

from vibesensor.domain.car import CarSnapshot
from vibesensor.recording.run_metadata import run_metadata_from_mapping
from vibesensor.summary.run_context_warning import car_settings_changed_warning

_TIRE = {"tire_width_mm": 245.0, "tire_aspect_pct": 40.0, "rim_in": 19.0}
_METADATA = run_metadata_from_mapping(
    {
        "run_id": "run-1",
        "raw_sample_rate_hz": 800,
        "analysis_settings_snapshot": _TIRE,
        "active_car_snapshot": {"id": "car-a", "name": "Track Car", "type": "coupe"},
    }
)


def test_a_car_changed_since_the_run_warns() -> None:
    other_car = CarSnapshot(
        car_id="car-b",
        name="Daily Car",
        car_type="wagon",
        aspects={"tire_width_mm": 225.0, "tire_aspect_pct": 45.0, "rim_in": 18.0},
    )

    assert car_settings_changed_warning(_METADATA, other_car) == {
        "code": "car_settings_changed",
        "severity": "warn",
        "applies_to": "order_analysis",
        "title": {"_i18n_key": "RUN_CONTEXT_WARNING_CAR_SETTINGS_CHANGED_TITLE"},
        "detail": {
            "_i18n_key": "RUN_CONTEXT_WARNING_CAR_SETTINGS_CHANGED_DETAIL",
            "run_car": "Track Car (coupe)",
            "current_car": "Daily Car (wagon)",
        },
    }


def test_the_same_settings_or_no_active_car_do_not_warn() -> None:
    same_settings = CarSnapshot(car_id="car-b", name="Twin", car_type="coupe", aspects=_TIRE)

    assert car_settings_changed_warning(_METADATA, same_settings) is None
    assert car_settings_changed_warning(_METADATA, None) is None
