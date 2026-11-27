"""The active car's analysis settings over the defaults."""

from __future__ import annotations

from vibesensor.domain.analysis_settings import AnalysisSettingsSnapshot
from vibesensor.settings.services import build_settings_services


def test_derivation_service_has_no_references_without_active_car() -> None:
    service = build_settings_services().car_settings

    snapshot = service.analysis_settings_snapshot()

    assert snapshot.tire_width_mm == 0.0
    assert snapshot.final_drive_ratio == 0.0
    assert (
        snapshot.tire_deflection_factor
        == AnalysisSettingsSnapshot.DEFAULTS["tire_deflection_factor"]
    )
    assert service.active_car_snapshot() is None


def test_derivation_service_merges_active_car_aspects_with_defaults() -> None:
    services = build_settings_services()
    created = services.car_settings.add_car(
        {"name": "Primary", "aspects": {"tire_width_mm": 255.0}}
    )
    services.car_settings.set_active_car(created.cars[0]["id"])
    service = services.car_settings

    snapshot = service.analysis_settings_snapshot()

    assert snapshot.tire_width_mm == 255.0
    assert snapshot.rim_in == 0.0


def test_derivation_service_projects_active_car_snapshot() -> None:
    services = build_settings_services()
    created = services.car_settings.add_car({"name": "Primary", "type": "coupe"})
    services.car_settings.set_active_car(created.cars[0]["id"])
    service = services.car_settings

    snapshot = service.active_car_snapshot()

    assert snapshot is not None
    assert snapshot.car_id == created.cars[0]["id"]
    assert snapshot.name == "Primary"
    assert snapshot.car_type == "coupe"
