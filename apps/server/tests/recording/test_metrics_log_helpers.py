"""What the recorder stores per tick and at Stop, and when it stops by itself."""

from __future__ import annotations

from unittest.mock import ANY

import pytest
from test_support.history_db_lifecycle import run_samples
from test_support.recorder import record_tick, started_run, started_run_with_sample
from test_support.synthetic_samples import live_metrics

from vibesensor.domain.run_status import RunStatus
from vibesensor.history.history_db import HistoryDB


def _stored_runs(db: HistoryDB) -> list[tuple[str, str, int, RunStatus]]:
    return [(r.run_id, r.start_time_utc, r.sample_count, r.status) for r in db.list_runs()]


def test_a_tick_stores_a_row_per_active_sensor(make_logger, history_db) -> None:
    run = started_run_with_sample(make_logger(history_db=history_db))

    (row,) = run_samples(history_db, run.run_id)
    assert row.sensor_id == "aabbccddee01"
    assert row.sensor_name == "front-left wheel"
    assert row.location == "front_left_wheel"
    peak = row.top_peaks[0]
    assert (peak.hz, peak.amp) == (15.0, 0.12)
    assert (peak.vibration_strength_db, peak.strength_bucket) == (22.0, "l2")
    assert row.strength_peak_amp_g == 0.15
    assert row.strength_floor_amp_g == 0.003


@pytest.mark.parametrize(
    ("configure", "expected_source", "expected_speed_kmh"),
    [
        pytest.param(
            lambda rig: (rig.gps_speed(10.0), rig.manual(72.0)), "manual", 72.0, id="manual"
        ),
        pytest.param(lambda rig: rig.gps_speed(10.0), "gps", 36.0, id="gps"),
        pytest.param(lambda rig: rig.manual_fallback(36.0), "gps_unaligned", None, id="fallback"),
        pytest.param(
            lambda rig: setattr(rig.gps, "enabled", False), "gps_unaligned", None, id="none"
        ),
    ],
)
def test_a_row_gets_the_speed_of_its_own_window(
    make_logger,
    history_db,
    speed_rig,
    configure,
    expected_source: str,
    expected_speed_kmh: float | None,
) -> None:
    """The fallback speed measured nothing, so a row does not take it."""
    configure(speed_rig)
    run = started_run_with_sample(make_logger(history_db=history_db, gps_monitor=speed_rig.service))

    (row,) = run_samples(history_db, run.run_id)
    assert row.speed_source == expected_source
    assert row.speed_kmh == (
        None if expected_speed_kmh is None else pytest.approx(expected_speed_kmh, abs=0.01)
    )


def test_stop_without_samples_records_the_run_in_history_with_an_error(
    make_logger, history_db
) -> None:
    # A run that captured nothing (sensor gone, or its timestamps unusable) must
    # not vanish: History shows it with the reason, and so does the recorder status.
    logger = make_logger(history_db=history_db)

    run_id = logger.start_recording().run_id
    logger.stop_recording()
    assert logger.post_analysis.wait(timeout_s=10.0)

    run = history_db.get_run(run_id)
    assert run is not None
    assert run.status == "error"
    assert run.error_message == "No samples collected during run"
    status = logger.status()
    assert status.last_completed_run_id == run_id
    assert status.last_completed_run_error == "No samples collected during run"


def test_metrics_from_before_the_run_are_not_stored(make_logger, history_db) -> None:
    logger = make_logger(history_db=history_db)
    run = started_run(logger)

    assert logger.flush_tick() == (run.run_id, None)
    assert history_db.list_runs() == []


def test_the_first_frame_creates_the_history_run(make_logger, history_db) -> None:
    run = started_run_with_sample(make_logger(history_db=history_db))

    assert _stored_runs(history_db) == [(run.run_id, run.start_time_utc, 1, RunStatus.RECORDING)]


class _LateMetrics:
    """A processor whose sensors stopped over 2 s ago, with metrics still to compute."""

    def __init__(self, registry) -> None:
        self._registry = registry
        self._computed = False

    def flush_sensor_buffer(self, sensor_id: str, *, reason: str) -> None:
        pass

    def latest_sample_xyz(self, sensor_id: str) -> tuple[float, float, float]:
        return (0.01, 0.02, 0.03)

    def latest_sample_rate_hz(self, sensor_id: str) -> int:
        return 800

    def compute_metrics(self, sensor_id: str, sample_rate_hz: int | None = None) -> None:
        self._computed = True

    def latest_metrics(self, sensor_id: str):
        if self._computed:
            return self._registry.get(sensor_id).latest_metrics
        return live_metrics(with_spectrum=False)

    def sensors_with_recent_data(self, sensor_ids: list[str], max_age_s: float) -> list[str]:
        return []


@pytest.mark.parametrize("processor", [None, _LateMetrics], ids=["recent", "stopped-long-ago"])
def test_stop_flushes_the_first_pending_batch(
    make_logger, history_db, fake_registry, monkeypatch: pytest.MonkeyPatch, processor
) -> None:
    logger = make_logger(
        history_db=history_db,
        registry=fake_registry,
        processor=processor and processor(fake_registry),
    )
    monkeypatch.setattr(logger.post_analysis, "schedule", lambda _run_id: None)
    run_id = logger.start_recording().run_id
    fake_registry.get("aabbccddee01").frames_total = 1

    logger.stop_recording()

    assert _stored_runs(history_db) == [(run_id, ANY, 1, RunStatus.ANALYZING)]


def test_starting_again_flushes_and_analyses_the_run_it_ends(
    make_logger, history_db, monkeypatch: pytest.MonkeyPatch
) -> None:
    scheduled: list[str] = []
    logger = make_logger(history_db=history_db)
    monkeypatch.setattr(logger.post_analysis, "schedule", scheduled.append)
    first_run_id = logger.start_recording().run_id
    logger.registry.get("aabbccddee01").frames_total = 1

    next_status = logger.start_recording()

    assert _stored_runs(history_db) == [(first_run_id, ANY, 1, RunStatus.ANALYZING)]
    assert scheduled == [first_run_id]
    assert next_status.run_id != first_run_id


def test_a_create_run_failure_shows_in_the_status(make_logger, failing_create_run_db) -> None:
    logger = make_logger(history_db=failing_create_run_db)

    started_run_with_sample(logger)

    write_error = str(logger.status().write_error)
    assert "history create_run failed" in write_error
    assert "create_run boom" in write_error


@pytest.mark.parametrize(
    ("silent_s", "stop_reason"),
    [(5.0, None), (61.0, "no_data_timeout")],
    ids=["brief-gap", "a-minute"],
)
def test_a_minute_without_data_stops_the_run(
    make_logger,
    no_active_registry,
    monkeypatch: pytest.MonkeyPatch,
    silent_s: float,
    stop_reason: str | None,
) -> None:
    logger = make_logger(registry=no_active_registry)
    run = started_run(logger)
    monkeypatch.setattr(
        "vibesensor.recording.recorder.time.monotonic", lambda: run.start_mono_s + silent_s
    )

    assert logger.flush_tick() == (run.run_id, stop_reason)


def test_written_rows_count_as_data_progress(make_logger, history_db) -> None:
    logger = make_logger(history_db=history_db)
    run = started_run_with_sample(logger)
    # No frame was counted for an hour, but this tick still writes rows.
    run.last_data_mono_s -= 3600.0

    assert logger.flush_tick() == (run.run_id, None)


def test_a_run_keeps_the_settings_it_started_with(
    make_logger, history_db, mutable_fake_settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    logger = make_logger(settings_reader=mutable_fake_settings, history_db=history_db)
    monkeypatch.setattr(logger.post_analysis, "schedule", lambda _run_id: None)
    run = started_run(logger)

    mutable_fake_settings.values["tire_width_mm"] = 315.0
    record_tick(logger)
    logger.stop_recording()

    metadata = history_db.get_run_metadata(run.run_id)
    assert metadata is not None
    assert metadata.analysis_settings.tire_width_mm == 285.0
