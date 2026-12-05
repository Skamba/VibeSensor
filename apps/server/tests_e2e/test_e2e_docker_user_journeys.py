"""
Covers E2E-1..E2E-8 user journeys against a process-backed server.

Run locally via `make test-e2e`.
"""

from __future__ import annotations

import re

import pytest

from tests_e2e._docker_edge_helpers import _cleanup_run, _wait_complete
from tests_e2e.e2e_helpers import (
    api_json,
    api_request,
    assert_export_entries,
    fetch_export,
    fetch_report_pdf,
    parse_export_zip,
    pdf_text,
    remove_all_sensors,
    run_simulator,
    sim_sensor_ids,
)

pytestmark = pytest.mark.e2e

MAC_RE = re.compile(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$")
LOCATION_CODES = (
    "front_left_wheel",
    "front_right_wheel",
    "rear_left_wheel",
    "rear_right_wheel",
)
# Insights parts written in the requested language; everything else is analysis output.
_LOCALIZED_INSIGHTS = frozenset({"owner", "checks", "warnings"})


# Journeys exercise full reports, so record several analysis windows per run.
_SIM_DURATION_S = 8.0


def _record(e2e_env: dict[str, str]) -> str:
    base_url = e2e_env["base_url"]
    run_id = str(api_json(base_url, "/api/recording/start", method="POST")["run_id"])
    try:
        run_simulator(e2e_env, duration_s=_SIM_DURATION_S, count=4)
    finally:
        api_json(base_url, "/api/recording/stop", method="POST")
    _wait_complete(base_url, run_id)
    return run_id


def test_sensors_and_cars_journey_e2e(e2e_env: dict[str, str]) -> None:
    base_url = e2e_env["base_url"]
    cars_before = api_json(base_url, "/api/settings/cars")
    original_active_car_id = str(cars_before["active_car_id"])
    created_car_id: str | None = None
    run_id: str | None = None
    # Ensure deterministic sensor count for E2E-1 assertions.
    remove_all_sensors(base_url)
    try:
        # E2E-1: Sensors appear as sensors.
        run_simulator(e2e_env, duration_s=_SIM_DURATION_S, count=4)
        sensors = api_json(base_url, "/api/sensors")["sensors"]
        assert len(sensors) == 4
        for sensor in sensors:
            assert sensor.get("id")
            mac = str(sensor.get("mac_address") or "")
            assert MAC_RE.match(mac)
        seen_sensor_ids = sorted(str(sensor["id"]) for sensor in sensors)
        assert seen_sensor_ids == sorted(sim_sensor_ids(4))

        # E2E-2: Assign locations (conflicts: test_e2e_docker_sensor_locations).
        locations = api_json(base_url, "/api/sensor-locations")["locations"]
        location_labels = {entry["code"]: entry["label"] for entry in locations}
        for sensor_id, code in zip(seen_sensor_ids, LOCATION_CODES, strict=True):
            assigned = api_json(
                base_url,
                f"/api/sensors/{sensor_id}/location",
                method="POST",
                body={"location_code": code},
            )
            assert assigned["id"] == sensor_id
            assert assigned["location_code"] == code
            assert assigned["name"] == location_labels[code]
            assert MAC_RE.match(str(assigned.get("mac_address") or ""))

        sensors_after_assign = {
            str(sensor["id"]): sensor["location_code"]
            for sensor in api_json(base_url, "/api/sensors")["sensors"]
        }
        for sensor_id, code in zip(seen_sensor_ids, LOCATION_CODES, strict=True):
            assert sensors_after_assign[sensor_id] == code

        # E2E-3: Create a car profile and make it active.
        baseline_car_ids = {str(car["id"]) for car in cars_before["cars"]}
        car_aspects = {
            "tire_width_mm": 245.0,
            "tire_aspect_pct": 40.0,
            "rim_in": 19.0,
            "final_drive_ratio": 3.15,
            "current_gear_ratio": 0.91,
        }
        cars_after_add = api_json(
            base_url,
            "/api/settings/cars",
            method="POST",
            body={"name": "E2E Journey Car", "type": "hatchback", "aspects": car_aspects},
        )
        created_car = next(
            car for car in cars_after_add["cars"] if str(car["id"]) not in baseline_car_ids
        )
        created_car_id = str(created_car["id"])
        api_json(
            base_url,
            "/api/settings/cars/active",
            method="PUT",
            body={"car_id": created_car_id},
        )
        cars_active = api_json(base_url, "/api/settings/cars")
        assert cars_active["active_car_id"] == created_car_id
        active_car = next(car for car in cars_active["cars"] if str(car["id"]) == created_car_id)
        for key, value in car_aspects.items():
            assert float(active_car["aspects"][key]) == pytest.approx(value)
        analysis_settings = api_json(base_url, "/api/settings/analysis")
        for key, value in car_aspects.items():
            assert float(analysis_settings[key]) == pytest.approx(value)

        # E2E-4: Changed wheel size appears in run metadata.
        updated_tire = {"tire_width_mm": 275.0, "tire_aspect_pct": 35.0, "rim_in": 20.0}
        api_json(
            base_url,
            f"/api/settings/cars/{created_car_id}",
            method="PUT",
            body={"aspects": updated_tire},
        )
        run_id = _record(e2e_env)
        metadata = api_json(base_url, f"/api/history/{run_id}")["metadata"]
        settings_snapshot = metadata["analysis_settings_snapshot"]
        for key, value in updated_tire.items():
            assert float(settings_snapshot[key]) == pytest.approx(value)
        reference_context = metadata.get("reference_context")
        assert reference_context is None or "tire_circumference_m" not in reference_context
        assert "tire_circumference_m" not in metadata
    finally:
        if run_id is not None:
            _cleanup_run(base_url, run_id)
        remove_all_sensors(base_url)
        if created_car_id is not None:
            api_json(
                base_url,
                "/api/settings/cars/active",
                method="PUT",
                body={"car_id": original_active_car_id},
            )
            api_json(
                base_url,
                f"/api/settings/cars/{created_car_id}",
                method="DELETE",
                expected_status=(200, 400, 404),
            )


@pytest.mark.usefixtures("restore_speed_source")
def test_manual_speed_export_and_delete_journey_e2e(e2e_env: dict[str, str]) -> None:
    # E2E-5/6/7: Manual speed, ZIP export format, and delete semantics.
    base_url = e2e_env["base_url"]
    remove_all_sensors(base_url)
    run_id: str | None = None
    try:
        api_json(
            base_url,
            "/api/settings/speed-source",
            method="PUT",
            body={"speed_source": "manual", "manual_speed_kph": 80},
        )
        speed_now = api_json(base_url, "/api/settings/speed-source")
        assert float(speed_now["manual_speed_kph"]) == pytest.approx(80.0)

        run_id = _record(e2e_env)
        export_resp = fetch_export(base_url, run_id)
        assert str(export_resp.headers.get("content-type", "")).startswith("application/zip")
        run_details, rows, names = parse_export_zip(export_resp.body)
        assert_export_entries(names, run_id)
        assert str(run_details.get("run_id")) == run_id
        assert rows
        speed_values = [
            float(row["speed_kmh"]) for row in rows if row.get("speed_kmh") not in (None, "")
        ]
        assert len(speed_values) >= 10
        close_to_80 = [value for value in speed_values if abs(value - 80.0) <= 2.0]
        assert len(close_to_80) >= max(5, int(len(speed_values) * 0.8))

        deleted = api_json(base_url, f"/api/history/{run_id}", method="DELETE")
        assert deleted == {"run_id": run_id, "status": "deleted"}
        history_after_delete = api_json(base_url, "/api/history")["runs"]
        assert all(str(run["run_id"]) != run_id for run in history_after_delete)
        for path in ("", "/insights", "/report.pdf", "/export"):
            api_request(base_url, f"/api/history/{run_id}{path}", expected_status=404)
        api_json(base_url, f"/api/history/{run_id}", method="DELETE", expected_status=404)
    finally:
        if run_id is not None:
            _cleanup_run(base_url, run_id)
        remove_all_sensors(base_url)


@pytest.mark.usefixtures("restore_language")
def test_language_and_pdf_journey_e2e(e2e_env: dict[str, str]) -> None:
    # E2E-8: Language differences in insights and PDF report.
    base_url = e2e_env["base_url"]
    remove_all_sensors(base_url)
    run_id: str | None = None
    try:
        api_json(base_url, "/api/settings/language", method="PUT", body={"language": "nl"})
        run_id = _record(e2e_env)

        insights_nl = api_json(base_url, f"/api/history/{run_id}/insights?lang=nl")
        insights_en = api_json(base_url, f"/api/history/{run_id}/insights?lang=en")
        assert insights_en["findings"], f"expected findings for run {run_id}"
        checks_en = {str(item.get("check_key")) for item in insights_en["run_suitability"]}
        assert "SUITABILITY_CHECK_SPEED_VARIATION" in checks_en
        # Analysis output is language-neutral: only the localized texts differ.
        assert {k: v for k, v in insights_en.items() if k not in _LOCALIZED_INSIGHTS} == {
            k: v for k, v in insights_nl.items() if k not in _LOCALIZED_INSIGHTS
        }
        assert [w["code"] for w in insights_en["warnings"]] == [
            w["code"] for w in insights_nl["warnings"]
        ]

        pdf_nl = fetch_report_pdf(base_url, run_id, lang="nl")
        pdf_en = fetch_report_pdf(base_url, run_id, lang="en")
        assert str(pdf_nl.headers.get("content-type", "")).startswith("application/pdf")
        assert str(pdf_en.headers.get("content-type", "")).startswith("application/pdf")
        # The requested language wins over the run's recorded language.
        text_nl = pdf_text(pdf_nl.body)
        text_en = pdf_text(pdf_en.body)
        assert "vibesensor-trillingsrapport" in text_nl
        assert "voor de werkplaats" in text_nl
        assert "vibesensor vibration report" in text_en
        assert "for the workshop" in text_en
    finally:
        if run_id is not None:
            _cleanup_run(base_url, run_id)
        remove_all_sensors(base_url)
