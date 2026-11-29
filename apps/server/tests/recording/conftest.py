"""Shared fixtures for recorder tests.

``make_logger`` builds a ``RunRecorder`` with test defaults. Speed comes from
real GPS/OBD speed-source services (``speed_rig``) and persistence from a real
sqlite ``HistoryDB`` (``history_db``); only the sensor registry/processor and
settings readers are lightweight stubs.
"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from test_support.obd_runtime import build_connected_obd_runtime_parts
from test_support.synthetic_samples import axis_spectrum

from vibesensor.domain.analysis_settings import AnalysisSettingsSnapshot
from vibesensor.domain.car import CarSnapshot
from vibesensor.history.history_db import HistoryDB
from vibesensor.ingest.sensor_timing import SensorTimingGuard
from vibesensor.live.payload_types import SensorMetrics
from vibesensor.recording.recorder import RunRecorder, RunRecorderConfig
from vibesensor.recording.run_schema import RunMetadata
from vibesensor.recording.sensor_frame import SensorFrame
from vibesensor.speed.gps_speed import GPSSpeedMonitor
from vibesensor.speed.obd.polling import ObdPidPollResult, ObdPollResult
from vibesensor.speed.obd.service import ObdService
from vibesensor.speed.source_coordinator import SpeedSourceService

# ---------------------------------------------------------------------------
# Fake collaborators
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class _FakeRecord:
    sensor_id: str
    name: str
    sample_rate_hz: int
    latest_metrics: SensorMetrics
    firmware_version: str = "1.0.0"
    frames_total: int = 0
    frames_dropped: int = 0
    expected_frames_dropped: int = 0
    queue_overflow_drops: int = 0
    expected_queue_overflow_drops: int = 0
    server_queue_drops: int = 0
    parse_errors: int = 0
    timing_guard: SensorTimingGuard = field(default_factory=SensorTimingGuard)


@dataclass(frozen=True, slots=True)
class _FakeSnapshot:
    sensor_id: str


class _FakeRegistry:
    """Registry with one active and one stale sensor."""

    def __init__(self) -> None:
        self._records: dict[str, _FakeRecord] = {
            "aabbccddee01": _FakeRecord(
                sensor_id="aabbccddee01",
                name="front-left wheel",
                sample_rate_hz=800,
                latest_metrics={
                    "combined": {
                        "peaks": [{"hz": 15.0, "amp": 0.12}],
                        "strength_metrics": {
                            "vibration_strength_db": 22.0,
                            "strength_bucket": "l2",
                            "peak_amp_g": 0.15,
                            "noise_floor_amp_g": 0.003,
                            "top_peaks": [
                                {
                                    "hz": 15.0,
                                    "amp": 0.12,
                                    "vibration_strength_db": 22.0,
                                    "strength_bucket": "l2",
                                },
                            ],
                        },
                    },
                    "x": axis_spectrum((15.0, 0.12)),
                    "y": axis_spectrum((16.0, 0.08)),
                    "z": axis_spectrum((14.0, 0.07)),
                },
            ),
            "aabbccddee02": _FakeRecord(
                sensor_id="aabbccddee02",
                name="rear-right wheel",
                sample_rate_hz=800,
                latest_metrics={
                    "combined": {
                        "peaks": [{"hz": 28.0, "amp": 0.26}],
                        "strength_metrics": {
                            "vibration_strength_db": 28.0,
                            "strength_bucket": "l4",
                            "peak_amp_g": 0.26,
                            "noise_floor_amp_g": 0.004,
                            "top_peaks": [
                                {
                                    "hz": 28.0,
                                    "amp": 0.26,
                                    "vibration_strength_db": 28.0,
                                    "strength_bucket": "l4",
                                },
                            ],
                        },
                    },
                    "x": axis_spectrum((28.0, 0.26)),
                    "y": axis_spectrum((29.0, 0.20)),
                    "z": axis_spectrum((27.0, 0.19)),
                },
            ),
        }

    def active_sensor_ids(self) -> list[str]:
        return ["aabbccddee01"]

    def sensor_snapshots(self) -> list[_FakeSnapshot]:
        return [_FakeSnapshot(sensor_id) for sensor_id in self.active_sensor_ids()]

    def get(self, sensor_id: str) -> _FakeRecord | None:
        return self._records.get(sensor_id)


class _FakeSensorSettings:
    """Stored locations of ``_FakeRegistry``'s two sensors; the names are placeholders."""

    def get_sensors(self) -> dict[str, dict[str, str]]:
        return {
            "aabbccddee01": {"name": "aabbccddee01", "location_code": "front_left_wheel"},
            "aabbccddee02": {"name": "aabbccddee02", "location_code": "rear_right_wheel"},
        }


class _SingleSensorRegistry(_FakeRegistry):
    """One live sensor, which the default sensor settings give no location."""

    def __init__(self, sensor_id: str) -> None:
        super().__init__()
        record = self._records["aabbccddee01"]
        record.sensor_id = sensor_id
        record.name = sensor_id
        self._sensor_id = sensor_id
        self._records = {sensor_id: record}

    def active_sensor_ids(self) -> list[str]:
        return [self._sensor_id]


class _NoActiveRegistry(_FakeRegistry):
    def active_sensor_ids(self) -> list[str]:
        return []


@dataclass(slots=True)
class SpeedRig:
    """Real GPS + OBD speed-source services, driven only through public APIs."""

    gps: GPSSpeedMonitor
    obd: ObdService
    service: SpeedSourceService

    def gps_speed(self, speed_mps: float | None) -> None:
        self.gps.speed_mps = speed_mps

    def manual(self, speed_kmh: float) -> None:
        self.service.apply_speed_source_settings(
            effective_speed_kmh=speed_kmh,
            manual_source_selected=True,
            selected_source="gps",
        )

    def manual_fallback(self, speed_kmh: float) -> None:
        """GPS selected but silent, so the configured manual speed takes over."""
        self.service.apply_speed_source_settings(
            effective_speed_kmh=speed_kmh,
            manual_source_selected=False,
            selected_source="gps",
        )
        self.gps.speed_mps = None

    def obd_reading(self, *, speed_kmh: float, rpm: float | None) -> None:
        self.service.apply_speed_source_settings(
            effective_speed_kmh=None,
            manual_source_selected=False,
            selected_source="obd2",
            obd_device_mac=_OBD_MAC,
            obd_device_name="OBDLink MX+",
        )
        now = time.monotonic()
        self.obd.apply_poll_cycle(
            ObdPollResult(
                rpm=_pid_result(rpm, now) if rpm is not None else ObdPidPollResult.skipped(),
                speed=_pid_result(speed_kmh, now),
            )
        )


_OBD_MAC = "02000000004d"


def _pid_result(value: float, started_at_s: float) -> ObdPidPollResult:
    return ObdPidPollResult(
        value=value,
        raw_response=None,
        error=None,
        duration_s=0.01,
        executed=True,
        started_at_s=started_at_s,
    )


def build_speed_rig() -> SpeedRig:
    gps = GPSSpeedMonitor(gps_enabled=True)
    obd = build_connected_obd_runtime_parts(clock=time.monotonic).obd
    return SpeedRig(
        gps=gps,
        obd=obd,
        service=SpeedSourceService(gps_monitor=gps, obd=obd),
    )


class _FakeProcessor:
    def __init__(self, registry: _FakeRegistry | None = None) -> None:
        self._registry = registry
        self.flush_calls: list[tuple[str, str]] = []

    def flush_sensor_buffer(
        self,
        sensor_id: str,
        *,
        reason: str = "sensor reset",
    ) -> None:
        self.flush_calls.append((sensor_id, reason))

    def latest_sample_xyz(self, sensor_id: str):
        return (0.01, 0.02, 0.03)

    def latest_sample_rate_hz(self, sensor_id: str):
        return 800

    def latest_analysis_time_range(self, sensor_id: str):
        return None

    def compute_metrics(self, sensor_id: str, sample_rate_hz: int | None = None) -> SensorMetrics:
        return self.latest_metrics(sensor_id)

    def latest_metrics(self, sensor_id: str) -> SensorMetrics:
        if self._registry is None:
            return {}
        rec = self._registry.get(sensor_id)
        return rec.latest_metrics if rec is not None else {}

    def sensors_with_recent_data(self, sensor_ids: list[str], max_age_s: float = 3.0) -> list[str]:
        return list(sensor_ids)


class _FakeAnalysisSettings:
    active_car: CarSnapshot | None = None

    def analysis_settings_snapshot(self) -> AnalysisSettingsSnapshot:
        return AnalysisSettingsSnapshot(
            tire_width_mm=285.0,
            tire_aspect_pct=30.0,
            rim_in=21.0,
            final_drive_ratio=3.08,
            current_gear_ratio=0.64,
        )

    def active_car_snapshot(self) -> CarSnapshot | None:
        return self.active_car


class _MutableFakeAnalysisSettings(_FakeAnalysisSettings):
    def __init__(self) -> None:
        self.values: dict[str, float] = {
            "tire_width_mm": 285.0,
            "tire_aspect_pct": 30.0,
            "rim_in": 21.0,
            "final_drive_ratio": 3.08,
            "current_gear_ratio": 0.64,
        }
        self.active_car: CarSnapshot | None = None

    def analysis_settings_snapshot(self) -> AnalysisSettingsSnapshot:
        return AnalysisSettingsSnapshot(**self.values)


class _FailingCreateRunHistoryDB(HistoryDB):
    def create_run(self, run_id: str, start_time_utc: str, metadata: RunMetadata) -> None:
        raise sqlite3.OperationalError("create_run boom")


class _FailingAppendHistoryDB(HistoryDB):
    """Fails append_samples enough times to exhaust the retry budget, then succeeds."""

    def __init__(self, db_path: Path) -> None:
        super().__init__(db_path)
        from vibesensor.recording.persistence_writer import MAX_APPEND_RETRIES

        self.append_failures_remaining = MAX_APPEND_RETRIES

    def append_samples(self, run_id: str, samples: list[SensorFrame]) -> int:
        if self.append_failures_remaining > 0:
            self.append_failures_remaining -= 1
            raise sqlite3.OperationalError("append boom")
        return super().append_samples(run_id, samples)


# ---------------------------------------------------------------------------
# Factory fixture — eliminates ~10 repeated kwargs per call site
# ---------------------------------------------------------------------------


def _make_logger(
    tmp_path: Path,
    *,
    registry: object | None = None,
    gps_monitor: object | None = None,
    processor: object | None = None,
    settings_reader: object | None = None,
    history_db: object | None = None,
    **extra: Any,
) -> RunRecorder:
    """Build a ``RunRecorder`` with sensible test defaults."""
    # Separate RunRecorderConfig fields from runtime-collaborator overrides.
    config_fields = {
        k: extra.pop(k)
        for k in list(extra)
        if k
        in (
            "metrics_log_hz",
            "sensor_model",
            "default_sample_rate_hz",
            "fft_window_size_samples",
            "accel_scale_g_per_lsb",
            "persist_history_db",
            "no_data_timeout_s",
        )
    }
    config = RunRecorderConfig(
        metrics_log_hz=config_fields.get("metrics_log_hz", 2),
        sensor_model=config_fields.get("sensor_model", "ADXL345"),
        default_sample_rate_hz=config_fields.get("default_sample_rate_hz", 800),
        fft_window_size_samples=config_fields.get("fft_window_size_samples", 1024),
        accel_scale_g_per_lsb=config_fields.get("accel_scale_g_per_lsb"),
        persist_history_db=config_fields.get("persist_history_db", True),
        **(
            {"no_data_timeout_s": config_fields["no_data_timeout_s"]}
            if "no_data_timeout_s" in config_fields
            else {}
        ),
    )
    reg = registry or _FakeRegistry()
    extra.setdefault("sensor_metadata_reader", _FakeSensorSettings())
    return RunRecorder(
        config,
        registry=reg,
        gps_monitor=gps_monitor or build_speed_rig().service,
        processor=processor or _FakeProcessor(registry=reg),
        settings_reader=settings_reader or _FakeAnalysisSettings(),
        history_db=history_db,
        **extra,
    )


@pytest.fixture
def make_logger(tmp_path: Path):
    """Factory fixture: call ``make_logger(...)`` to get a RunRecorder.

    Accepts the same keyword overrides as ``RunRecorder`` (e.g.
    ``make_logger(history_db=my_db, ui_preferences=my_ui_preferences)``).
    Any dependency not supplied gets a sensible fake default.
    """

    created: list[RunRecorder] = []

    def _factory(**kwargs: Any) -> RunRecorder:
        recorder = _make_logger(tmp_path, **kwargs)
        created.append(recorder)
        return recorder

    yield _factory
    # End the post-analysis worker before the test's databases are closed under it.
    for recorder in created:
        recorder.post_analysis.shutdown(timeout_s=5.0)


# ---------------------------------------------------------------------------
# Expose fake classes for direct use in tests via fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def fake_registry():
    """Return a fresh ``_FakeRegistry`` instance."""
    return _FakeRegistry()


@pytest.fixture
def speed_rig() -> SpeedRig:
    """Return real speed-source services with no speed yet."""
    return build_speed_rig()


@pytest.fixture
def history_db(tmp_path: Path):
    """Return a real sqlite ``HistoryDB`` in ``tmp_path``."""
    db = HistoryDB(tmp_path / "history.db")
    yield db
    db.close()


@pytest.fixture
def mutable_fake_settings():
    """Return a ``_MutableFakeAnalysisSettings`` instance."""
    return _MutableFakeAnalysisSettings()


@pytest.fixture
def failing_create_run_db(tmp_path: Path):
    db = _FailingCreateRunHistoryDB(tmp_path / "failing-create.db")
    yield db
    db.close()


@pytest.fixture
def failing_append_once_db(tmp_path: Path):
    db = _FailingAppendHistoryDB(tmp_path / "failing-append.db")
    yield db
    db.close()


@pytest.fixture
def single_sensor_registry():
    """Factory for a one-sensor registry whose sensor has no stored location."""
    return _SingleSensorRegistry


@pytest.fixture
def no_active_registry():
    """Return a ``_NoActiveRegistry`` instance."""
    return _NoActiveRegistry()
