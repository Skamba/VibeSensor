"""Diagnosis accuracy benchmark: simulated drives through the real pipeline.

Each case replays a simulator scenario (the committed scripted scenarios plus a
few drives defined in ``benchmark_drives``) for two cars: the default car, whose engine
orders sit on top of wheel orders, and a car whose orders do not coincide.
Sensor waveforms come from the simulator's sensor model and go through UDP
ingest, clock sync, DSP, recording with raw capture, post-analysis, the
diagnosis and the report view (``test_support.sim_pipeline``).

Expectations are declared from what each scenario injects (which profile on
which sensors), never from the analysis code: order frequencies and markers are
checked against the benchmark's own tire/ratio math (``benchmark_checks``).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from benchmark_checks import (
    assert_case,
    assert_frame_integrity,
    assert_loose_mount_warnings,
    assert_pdf_text,
)
from benchmark_drives import (
    CARS,
    CASES,
    CI_SEED,
    DEFAULT_CAR,
    FAULT_AMPLITUDES,
    FL_IMBALANCE,
    SENSORS,
    Case,
    FaultAmplitudes,
    bench_profiles,
    drive_phase,
    sweep_drive,
)
from test_support.analysis import sample_columns_of
from test_support.sim_pipeline import SimPipelineResult, SpeedSource, run_sim_pipeline

from vibesensor.analysis.phase_segmentation import segment_run_phases
from vibesensor.domain.driving_segment import DrivingPhase
from vibesensor.recording.sensor_frame import SensorFrame
from vibesensor.simulator.profiles import PROFILE_LIBRARY
from vibesensor.simulator.road_surface import generated_road
from vibesensor.simulator.scripted_scenario_models import PhaseOverride


@pytest.fixture(autouse=True)
def _bench_profiles(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, profile in bench_profiles().items():
        monkeypatch.setitem(PROFILE_LIBRARY, name, profile)


# One drive per report variant (fault, weak evidence, no fault) is also rendered
# to PDF, in English and Dutch, and checked by its text.
PDF_CASES = frozenset(
    {
        ("front-right-cruise-shimmy", "default"),
        ("bench-faint-intermittent-engine", "default"),
        ("bench-healthy-sweep", "other"),
        ("bench-rear-right-wheel-sweep", "default"),
        ("bench-cabin-only-wheel-sweep", "default"),
        ("bench-one-sensor-rear-right-imbalance-felt-at-front-left-sweep", "default"),
        ("bench-front-brake-judder-stops", "default"),
        ("bench-fwd-front-driveline-sweep", "fwd"),
        ("bench-healthy-sweep", "fwd"),
        ("bench-inline6-firing-top-gear-sweep", "inline_6"),
    }
)
MATRIX_SEEDS = (2, 3, 4, 5, 6)
MATRIX_MIN_PASSES = 4


CASE_PARAMS = [
    pytest.param(case, car_key, id=f"{case.case_id}-{car_key}")
    for case in CASES
    if case.physical_only is None or FAULT_AMPLITUDES is FaultAmplitudes.PHYSICAL
    for car_key in case.cars
]


def _run_case(case: Case, car_key: str, seed: int, tmp_path: Path) -> None:
    car = CARS[car_key]
    result = run_sim_pipeline(
        tmp_path,
        car=car,
        sensors=case.sensors(),
        scenario_name=case.case_id,
        phases=case.phases,
        sensor_seed=seed,
        car_start=case.car_start,
        speed_source=case.speed_source,
        obd_rpm=case.obd_rpm,
        speed_lag_s=case.speed_lag_s,
        speed_report_period_s=case.speed_report_period_s,
        obd_speed_over_read=case.obd_speed_over_read,
        road=None if case.idealised_floor else generated_road(seed),
    )
    try:
        lossy = bool(case.frame_loss)
        expected = case.expected_for(car_key, result.diagnosis["source"])
        assert_case(result, car, expected, case)
        assert result.diagnosis["guided_phases"] == [
            step for step in case.guided_steps if step not in case.guided_undetected
        ]
        assert result.diagnosis["guided_phases_undetected"] == list(case.guided_undetected)
        if "coast_down" in case.guided_undetected:
            # A coast-down that never shed speed decides nothing.
            assert result.diagnosis["speed_dependence"] is None
        # The Live page's brake step counts each firm stop the analysis brakes in.
        assert result.guided_brake_stops == case.guided_firm_stops
        if not case.wifi_retry_loss:
            # Congested Wi-Fi may or may not drop a frame for good.
            assert_frame_integrity(result, lossy=lossy)
        assert_loose_mount_warnings(result, case)
        if (case.case_id, car_key) in PDF_CASES:
            assert_pdf_text(result, case, car)
    finally:
        result.history_db.close()


@pytest.mark.parametrize(("case", "car_key"), CASE_PARAMS)
def test_diagnosis_accuracy(case: Case, car_key: str, tmp_path: Path) -> None:
    _run_case(case, car_key, CI_SEED, tmp_path)


@pytest.mark.diagnostic_matrix
# The hang guard is per pipeline run (120 s); this test runs one per seed.
@pytest.mark.timeout(120 * len(MATRIX_SEEDS))
@pytest.mark.parametrize(("case", "car_key"), CASE_PARAMS)
def test_diagnosis_accuracy_across_seeds(case: Case, car_key: str, tmp_path: Path) -> None:
    failures: list[str] = []
    for seed in MATRIX_SEEDS:
        try:
            _run_case(case, car_key, seed, tmp_path / f"seed-{seed}")
        except AssertionError as exc:
            # A helper's bare assert can carry no message: name the error then.
            failures.append(f"seed {seed}: {(str(exc).splitlines() or [repr(exc)])[0]}")
    passes = len(MATRIX_SEEDS) - len(failures)
    assert passes >= MATRIX_MIN_PASSES, "\n".join(failures)


def test_clean_drive_report_passes_every_data_check(tmp_path: Path) -> None:
    case = next(case for case in CASES if case.case_id == "front-right-cruise-shimmy")
    result = run_sim_pipeline(
        tmp_path,
        car=DEFAULT_CAR,
        sensors=SENSORS,
        scenario_name=case.case_id,
        phases=case.phases,
        sensor_seed=CI_SEED,
    )
    try:
        quality = result.report.quality
        assert quality.checks
        assert [check.label for check in quality.checks if not check.passed] == []
        assert quality.all_passed, quality.warnings
    finally:
        result.history_db.close()


def test_gentle_firm_stops_count_on_a_late_one_hz_gps(tmp_path: Path) -> None:
    """The firm-stops step at its gentlest, 0.2 g from 80 to 20 km/h (8.5 s), on a 1 Hz GPS.

    The fixes come 0.8 s late, and the recorder flushes every 0.268 s (as the
    Pi did before its flush loop kept deadlines), so each new speed lands on an
    irregular tick, as when a fix's latency varies. The Live count has each
    stop, and the analysis brakes in each.
    """
    stop_s = 60.0 / (0.2 * 9.80665 * 3.6)
    phases = [drive_phase("brake-speed-up", 6.0, 70.0, 80.0, guided="brake")]
    for stop in range(3):
        phases += [
            drive_phase(f"brake-steady-{stop}", 4.0, 80.0, 80.0, guided="brake"),
            drive_phase(f"brake-{stop}", stop_s, 80.0, 20.0, guided="brake"),
            drive_phase(f"brake-speed-up-{stop}", 8.0, 20.0, 80.0, guided="brake"),
        ]
    result = run_sim_pipeline(
        tmp_path,
        car=DEFAULT_CAR,
        sensors=SENSORS,
        scenario_name="gentle-firm-stops",
        phases=tuple(phases),
        sensor_seed=CI_SEED,
        speed_lag_s=0.8,
        speed_report_period_s=1.0,
        flush_period_s=0.268,
    )
    try:
        assert result.guided_brake_stops == 3
        samples = [
            frame for batch in result.history_db.iter_run_samples(result.run_id) for frame in batch
        ]
        segments = segment_run_phases(sample_columns_of(samples))[1]
        braking = [seg for seg in segments if seg.phase is DrivingPhase.BRAKING]
        assert len(braking) == 3, [(seg.start_t_s, seg.end_t_s) for seg in braking]
    finally:
        result.history_db.close()


def test_a_drive_cut_off_before_stop_is_recovered_and_diagnosed(tmp_path: Path) -> None:
    """The ignition cuts the Pi's power mid-drive: the next start analyses what was saved.

    The run is not lost as an error: startup ends it at its last saved sample,
    rebuilds its raw capture from the files on disk and analyses it from raw
    replay, with the same diagnosis as a drive stopped normally, and the report
    says the recording was cut off.
    """
    fault = FL_IMBALANCE
    phases = (*sweep_drive(*fault), drive_phase("cruise", 13.0, 70.0, 70.0, *fault))
    result = run_sim_pipeline(
        tmp_path,
        car=DEFAULT_CAR,
        sensors=SENSORS,
        scenario_name="power-cut-drive",
        phases=phases,
        sensor_seed=CI_SEED,
        cut_power=True,
    )
    try:
        assert result.metadata.interrupted
        run = result.history_db.get_run(result.run_id)
        assert run is not None and run.status == "complete"
        assert run.end_time_utc is not None
        payload = result.analysis.payload
        assert payload["duration_s"] == pytest.approx(35.0, abs=1.5)
        assert payload["analysis_metadata"]["raw_capture_mode"] == "raw_backed"
        diagnosis = result.diagnosis
        assert (diagnosis["verdict"], diagnosis["source"], diagnosis["zone"]) == (
            "fault",
            "wheel/tire",
            "front_left_wheel",
        )
        assert "recording_interrupted" in {warning["code"] for warning in payload["warnings"]}
        assert any("power was lost" in warning for warning in result.report.quality.warnings)
    finally:
        result.history_db.close()


def test_recording_stops_at_the_configured_cap_and_is_still_analysed(tmp_path: Path) -> None:
    fault = FL_IMBALANCE
    phases = (*sweep_drive(*fault), drive_phase("cruise", 13.0, 70.0, 70.0, *fault))
    assert sum(phase.duration_s for phase in phases) == 35.0
    result = run_sim_pipeline(
        tmp_path,
        car=DEFAULT_CAR,
        sensors=SENSORS,
        scenario_name="capped-drive",
        phases=phases,
        sensor_seed=CI_SEED,
        max_recording_duration_s=20.0,
    )
    try:
        assert result.stop_reason == "max_duration"
        payload = result.analysis.payload
        assert payload["duration_s"] == pytest.approx(20.0, abs=1.0)
        # The report is dated by the stop, not by when post-analysis ran.
        run = result.history_db.get_run(result.run_id)
        assert run is not None and run.end_time_utc is not None
        assert payload["end_time_utc"] == run.end_time_utc
        assert payload["report_date"] == run.end_time_utc
        diagnosis = result.diagnosis
        assert (diagnosis["verdict"], diagnosis["source"], diagnosis["zone"]) == (
            "fault",
            "wheel/tire",
            "front_left_wheel",
        )
    finally:
        result.history_db.close()


def _rows(result: SimPipelineResult) -> list[SensorFrame]:
    return [frame for batch in result.history_db.iter_run_samples(result.run_id) for frame in batch]


# A typed-in fallback speed none of these drives holds, so a recorded one would show.
_FALLBACK_KMH = 50.0


@pytest.mark.parametrize("speed_source", ["gps", "obd2"])
def test_a_live_speed_dropout_is_recorded_as_unknown_not_as_the_fallback_speed(
    tmp_path: Path, speed_source: SpeedSource
) -> None:
    fault = FL_IMBALANCE
    phases = (*sweep_drive(*fault), drive_phase("cruise", 13.0, 70.0, 70.0, *fault))
    result = run_sim_pipeline(
        tmp_path,
        car=DEFAULT_CAR,
        sensors=SENSORS,
        scenario_name="speed-dropout",
        phases=phases,
        sensor_seed=CI_SEED,
        speed_source=speed_source,
        fallback_speed_kmh=_FALLBACK_KMH,
        speed_dropout_s=(24.0, 31.0),
    )
    try:
        rows = _rows(result)
        assert {row.speed_source for row in rows} == {speed_source, f"{speed_source}_unaligned"}
        lost = [row for row in rows if 26.0 <= row.t_s <= 31.0]
        assert lost and all(row.speed_kmh is None for row in lost), [
            (row.t_s, row.speed_kmh) for row in lost
        ]
        assert all(row.speed_source == f"{speed_source}_unaligned" for row in lost)
        diagnosis = result.diagnosis
        assert (diagnosis["verdict"], diagnosis["source"], diagnosis["zone"]) == (
            "fault",
            "wheel/tire",
            "front_left_wheel",
        )
        source_name = "GPS" if speed_source == "gps" else "OBD-II"
        gap = [w for w in result.analysis.payload["warnings"] if w["code"] == "speed_missing"]
        assert len(gap) == 1, result.analysis.payload["warnings"]
        stated = " ".join(result.report.quality.warnings)
        # 7 s without a report; a window within a second of one still has its speed.
        assert re.search(f"{source_name} speed was missing for [56] s of the recording", stated), (
            stated
        )
    finally:
        result.history_db.close()


def test_a_drive_started_before_the_gps_has_a_fix_records_no_speed_until_it_has(
    tmp_path: Path,
) -> None:
    fault = FL_IMBALANCE
    phases = (*sweep_drive(*fault), drive_phase("cruise", 13.0, 70.0, 70.0, *fault))
    result = run_sim_pipeline(
        tmp_path,
        car=DEFAULT_CAR,
        sensors=SENSORS,
        scenario_name="gps-cold-start",
        phases=phases,
        sensor_seed=CI_SEED,
        fallback_speed_kmh=_FALLBACK_KMH,
        speed_dropout_s=(0.0, 8.0),
    )
    try:
        rows = _rows(result)
        early = [row for row in rows if row.t_s <= 8.0]
        assert early and all(row.speed_kmh is None for row in early), [
            (row.t_s, row.speed_kmh) for row in early
        ]
        assert all(row.speed_source == "gps_unaligned" for row in early)
        assert all(row.speed_kmh is not None for row in rows if row.t_s >= 10.0)
    finally:
        result.history_db.close()


def test_a_stop_is_recorded_at_zero_speed(tmp_path: Path) -> None:
    """A 1 Hz GPS reports the stop; its first 0.0 fixes are recorded, not a gap."""
    phases = (
        drive_phase("cruise", 6.0, 80.0, 80.0),
        drive_phase("brake", 6.0, 80.0, 0.0),
        drive_phase("stopped", 6.0, 0.0, 0.0),
        drive_phase("drive-off", 8.0, 0.0, 60.0),
        drive_phase("cruise-again", 10.0, 60.0, 60.0),
    )
    result = run_sim_pipeline(
        tmp_path,
        car=DEFAULT_CAR,
        sensors=SENSORS,
        scenario_name="stop",
        phases=phases,
        sensor_seed=CI_SEED,
        fallback_speed_kmh=_FALLBACK_KMH,
        speed_report_period_s=1.0,
    )
    try:
        rows = _rows(result)
        assert {row.speed_source for row in rows} == {"gps"}
        # Stopped from 12 s to 18 s; a row's speed is that of its analysis window.
        stopped = [row for row in rows if 13.5 <= row.t_s <= 18.0]
        assert stopped and all(row.speed_kmh == 0.0 for row in stopped), [
            (row.t_s, row.speed_kmh) for row in stopped
        ]
    finally:
        result.history_db.close()


@pytest.mark.parametrize(
    ("dropout_s", "faults"),
    [
        # The GPS never had a fix: no speed at all.
        pytest.param((0.0, 100.0), (), id="no-fix-healthy-car"),
        # A fix only for the last 7 s: too little speed to place any rhythm.
        pytest.param(
            (0.0, 28.0),
            FL_IMBALANCE,
            id="late-fix-wheel-fault",
        ),
    ],
)
def test_a_run_without_live_speed_for_most_of_it_could_check_nothing(
    tmp_path: Path, dropout_s: tuple[float, float], faults: tuple[PhaseOverride, ...]
) -> None:
    """No speed is no result: never "ruled out", never "no significant vibration"."""
    phases = (*sweep_drive(*faults), drive_phase("cruise", 13.0, 70.0, 70.0, *faults))
    result = run_sim_pipeline(
        tmp_path,
        car=DEFAULT_CAR,
        sensors=SENSORS,
        scenario_name="mostly-no-speed",
        phases=phases,
        sensor_seed=CI_SEED,
        fallback_speed_kmh=_FALLBACK_KMH,
        speed_dropout_s=dropout_s,
    )
    try:
        diagnosis = result.diagnosis
        assert diagnosis["verdict"] == "no_fault", diagnosis
        checks = {
            check["source"]: (check["status"], check["reason"])
            for check in diagnosis["source_checks"]
        }
        assert checks["wheel/tire"] == ("not_testable", "speed_missing"), checks
        assert checks["driveline"] == ("not_testable", "speed_missing"), checks
        assert checks["brakes"] == ("not_testable", "speed_missing"), checks
        # The car has a top-gear ratio: the engine RPM would have come from the speed.
        assert checks["engine"] == ("not_testable", "speed_missing"), checks
        assert not {status for status, _ in checks.values()} & {
            "candidate",
            "ruled_out",
            "ruled_out_estimated",
        }, checks
        owner = result.report.owner
        assert owner.headline == "No result: this run could not check for a cause"
        assert "GPS" in owner.next_step, owner.next_step
        engine_gap = next(gap for gap in owner.not_covered if gap.startswith("Engine:"))
        assert "the live speed (GPS or OBD-II) was missing" in engine_gap, engine_gap
        assert "top-gear ratio" not in engine_gap, engine_gap
        assert owner.covered is not None and "unknown" not in owner.covered, owner.covered
        if dropout_s == (0.0, 100.0):
            assert owner.covered.startswith(
                "No live speed was recorded, so the speeds and driving phases are not known;"
                " sensors at "
            ), owner.covered
        shop = " ".join(result.report.mechanic.shop)
        assert shop.endswith("neither indicates nor rules out a repair."), shop
    finally:
        result.history_db.close()


def test_a_long_speed_dropout_is_listed_as_not_covered(tmp_path: Path) -> None:
    """The checks a run with a dropout makes hold for the part with speed only."""
    phases = (*sweep_drive(), drive_phase("cruise", 13.0, 70.0, 70.0))
    result = run_sim_pipeline(
        tmp_path,
        car=DEFAULT_CAR,
        sensors=SENSORS,
        scenario_name="long-speed-dropout",
        phases=phases,
        sensor_seed=CI_SEED,
        fallback_speed_kmh=_FALLBACK_KMH,
        speed_dropout_s=(14.0, 28.0),
    )
    try:
        assert result.diagnosis["verdict"] == "no_fault", result.diagnosis
        not_covered = " ".join(result.report.owner.not_covered)
        assert re.search(
            r"The 1[34] s without GPS speed: any vibration there was not compared", not_covered
        ), not_covered
    finally:
        result.history_db.close()
