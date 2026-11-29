"""Tests for the /api/health endpoint registration."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_support.power import FakePiSysfs
from test_support.routes import iter_api_routes

from vibesensor.power.monitor import PowerMonitor
from vibesensor.web.router import create_router


@pytest.fixture
def _health_client(fake_state):
    """Return ``(client, state, app)`` for health-endpoint tests."""
    fake_state.processing_loop_state.processing_state = "ok"
    fake_state.processing_loop_state.processing_failure_count = 0
    app = FastAPI()
    app.include_router(create_router(fake_state))
    with TestClient(app) as client:
        yield client, fake_state, app


def test_health_endpoint_response_shape(_health_client):
    """Verify GET /api/health returns typed degradation, data-loss, and persistence state."""

    client, _state, _app = _health_client

    response = client.get("/api/health")

    assert response.status_code == 200
    result = response.json()
    assert result["status"] == "ok"
    assert result["startup_state"] == "ready"
    assert result["startup_phase"] == "ready"
    assert result["startup_error"] is None
    assert result["background_task_failures"] == {}
    assert result["db_corruption_detected"] is False
    assert result["processing_state"] == "ok"
    assert result["processing_failures"] == 0
    assert result["processing_failure_categories"] == {}
    assert result["processing_last_failure"] is None
    assert result["sample_rate_mismatch_count"] == 0
    assert result["frame_size_mismatch_count"] == 0
    assert result["degradation_reasons"] == []
    assert result["subsystems"]["runtime"] == {"status": "ready", "reason_codes": []}
    assert result["subsystems"]["updates"] == {"status": "ready", "reason_codes": []}
    assert result["data_loss"]["tracked_sensors"] == 0
    assert result["data_loss"]["buffer_overflow_drops"] == 0
    assert result["persistence"]["write_error"] is None
    assert result["persistence"]["analysis_in_progress"] is False
    assert result["persistence"]["analysis_queue_depth"] == 0
    assert result["persistence"]["analysis_queue_max_depth"] == 0
    assert result["persistence"]["analysis_active_run_id"] is None
    assert result["ingest"]["udp"]["queue_depth"] == 0
    assert result["ingest"]["udp"]["dropped_datagrams"] == 0
    assert result["ingest"]["raw_capture"]["queue_depth"] == 0
    assert result["ingest"]["ws_publish"]["active_connections"] == 0
    assert result["ingest"]["sensors"] == []


def test_health_endpoint_serializes_representative_degraded_snapshot(_health_client):
    client, state, _app = _health_client

    state.registry.data_loss_snapshot.return_value = {
        "tracked_sensors": 2,
        "affected_sensors": 1,
        "frames_dropped": 3,
        "queue_overflow_drops": 0,
        "server_queue_drops": 1,
        "parse_errors": 0,
    }
    state.run_recorder.health_snapshot.return_value = {
        "write_error": "history append_samples failed",
        "analysis_in_progress": True,
        "analysis_queue_depth": 2,
        "analysis_queue_max_depth": 5,
        "analysis_active_run_id": "run-42",
        "analysis_started_at": 1700000000.0,
        "analysis_elapsed_s": 5.0,
        "analysis_queue_oldest_age_s": 8.0,
        "analyzing_run_count": 1,
        "analyzing_oldest_age_s": 12.0,
        "samples_written": 100,
        "samples_dropped": 5,
        "last_completed_run_id": None,
        "last_completed_run_error": None,
    }
    state.processing_loop_state.processing_state = "degraded"
    state.processing_loop_state.processing_failure_count = 2
    state.processing_loop_state.processing_failure_categories = {"compute_all": 2}
    state.processing_loop_state.last_failure_category = "compute_all"
    state.processing_loop_state.last_failure_message = "worker pool failed"
    state.health_state.mark_failed("gps-speed", "gpsd unavailable")
    state.health_state.record_task_failure("metrics-log", "disk write failed")

    response = client.get("/api/health")

    assert response.status_code == 200
    result = response.json()
    assert result["status"] == "degraded"
    assert "startup_error" in result["degradation_reasons"]
    assert "persistence_write_error" in result["degradation_reasons"]
    assert result["startup_phase"] == "gps-speed"
    assert result["startup_error"] == "gpsd unavailable"
    assert result["background_task_failures"] == {"metrics-log": "disk write failed"}
    assert result["subsystems"]["runtime"]["status"] == "unhealthy"
    assert result["subsystems"]["recorder"]["status"] == "unhealthy"
    assert result["processing_failure_categories"] == {"compute_all": 2}
    assert result["processing_last_failure"] == "worker pool failed"
    assert result["data_loss"]["affected_sensors"] == 1
    assert result["persistence"]["write_error"] == "history append_samples failed"
    assert result["persistence"]["analysis_in_progress"] is True
    assert result["persistence"]["analysis_queue_depth"] == 2
    assert result["persistence"]["analysis_queue_max_depth"] == 5
    assert result["persistence"]["analysis_active_run_id"] == "run-42"


def test_health_endpoint_validates_through_fastapi_response_field(_health_client):
    """Verify FastAPI can validate the declared /api/health response model."""

    client, _state, app = _health_client
    route = next(
        r for r in iter_api_routes(app.router.routes) if getattr(r, "path", "") == "/api/health"
    )

    response = client.get("/api/health")
    payload = response.json()
    validated, errors = route.response_field.validate(payload, {}, loc=("response",))

    assert response.status_code == 200
    assert errors == []
    assert payload["status"] == "ok"
    assert payload["startup_state"] == "ready"
    assert payload["data_loss"]["tracked_sensors"] == 0
    assert payload["persistence"]["analysis_in_progress"] is False
    assert validated["status"] == "ok"


def test_health_reports_a_supply_dip_seen_this_boot_without_failing_the_server(
    fake_state, tmp_path
):
    """The power subsystem degrades; the status the update boot check reads stays ok."""
    state = fake_state
    sysfs = FakePiSysfs(tmp_path / "sys")
    state.power_monitor = PowerMonitor(hwmon_dir=sysfs.hwmon, thermal_path=sysfs.thermal)
    sysfs.set(undervoltage=True, celsius=63.4)
    state.power_monitor.poll()
    sysfs.set(undervoltage=False, celsius=63.4)
    state.power_monitor.poll()
    app = FastAPI()
    app.include_router(create_router(state))

    with TestClient(app) as client:
        result = client.get("/api/health").json()

    assert result["status"] == "ok"
    assert result["power"] == {
        "undervoltage_now": False,
        "undervoltage_seen": True,
        "temperature_c": 63.4,
        "temperature_state": "warm",
        "hottest_state_seen": "warm",
    }
    assert result["subsystems"]["power"] == {
        "status": "degraded",
        "reason_codes": ["undervoltage_seen"],
    }
