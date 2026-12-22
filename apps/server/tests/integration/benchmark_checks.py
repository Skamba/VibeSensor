"""What a benchmark drive's diagnosis, report and recording must say.

Order frequencies, levels and speeds are checked against what the simulator
injected and this module's own tire/ratio math, never against the analysis code.
"""

from __future__ import annotations

import io
import math
import re
from dataclasses import replace

import pytest
from benchmark_drives import (
    CABIN_TEXT,
    CI_SEED,
    DEFAULT_CAR,
    ONLY_WHEEL_SENSOR_TEXT,
    SENSORS,
    SPREAD_WHEEL_ZONES,
    UNLOCATED_WHEEL_TEXT,
    UNNOTICED_TURN_DEG,
    WHEEL_AXLE_TEXT_EN,
    WHEEL_ZONES,
    ZONE_TEXT_EN,
    Case,
    Expected,
)
from pypdf import PdfReader
from test_support.report_rendering import (
    propshaft_mentions,
    report_view_texts,
    wheel_speed_part_mentions,
)
from test_support.sim_pipeline import BenchCar, BenchSensor, SimPipelineResult

from vibesensor.analysis.constants import MIN_ANALYSIS_FREQ_HZ
from vibesensor.analysis.felt_ranking import FELT_LOCATIONS
from vibesensor.domain.locations import location_code_for_label, wheel_axle
from vibesensor.report.i18n import tr
from vibesensor.report.pdf import render_report_pdf
from vibesensor.report.view_model import build_report_view
from vibesensor.simulator.confounders import AccessoryTone, FlatSpot, SensorFixing
from vibesensor.simulator.fault_forces import OrderForce
from vibesensor.simulator.profiles import PROFILE_LIBRARY, Profile
from vibesensor.simulator.scripted_scenario_models import ScenarioPhase
from vibesensor.simulator.scripted_targeting import apply_phase
from vibesensor.simulator.sim_sensor import SimSensor, make_sensor_id

_UNEXPLAINED_HEADLINE_EN = "Vibration found, but no checked cause explains it"
_PDF_HEADLINES = {
    "fault": ("likely cause:", "waarschijnlijke oorzaak:"),
    "weak_evidence": (
        "not enough evidence to name a cause",
        "onvoldoende bewijs om een oorzaak te noemen",
    ),
    "no_fault": ("no significant vibration found", "geen noemenswaardige trilling gevonden"),
}

# The simulator's order keys as (base key, multiple of it): wheel_2x is the
# wheel's 2nd order, engine_2x the crank's.
_TONE_KEYS = {
    "wheel_1x": ("wheel_1x", 1.0),
    "wheel_2x": ("wheel_1x", 2.0),
    "shaft_1x": ("shaft_1x", 1.0),
    "engine_1x": ("engine_1x", 1.0),
    "engine_2x": ("engine_1x", 2.0),
}
_ORDER_BASES = {"T": "wheel_1x", "P": "shaft_1x", "E": "engine_1x"}
_ORDER_SOURCES = {"T": "wheel/tire", "P": "driveline", "E": "engine"}


def _tone(key: str, multiple: float) -> tuple[str, float]:
    """A simulator order tone as (base key, multiple of it); a wheel's tone may name its wheel."""
    base, base_multiple = _TONE_KEYS[key.partition("@")[0]]
    return base, base_multiple * multiple


def _order_keys(profile: Profile) -> list[tuple[str, float]]:
    """Each order tone and force *profile* plays, as ``(order_key, multiple)``."""
    return [(key, multiple) for key, multiple, _amps in profile.order_tones] + [
        (force.order_key, force.multiple) for force in profile.order_forces
    ]


def _order_tone(order_code: str) -> tuple[str, float]:
    """The simulator tone behind an order label: ``E1.5`` is the crank's 1.5th order."""
    return _ORDER_BASES[order_code[0]], float(order_code[1:])


def _engine_multiples(car: BenchCar) -> tuple[float, ...]:
    """The crank orders the car's engine shakes at, from its profile.

    E1 (the crank turning) and the firing rhythm: a four-stroke fires every
    cylinder once per two crank turns, E(n/2). The bench engines' built-in
    imbalance (an inline-3's E1, an inline-4's E2) adds no other order. Without
    a profile E1 and E2; an EV has no engine.
    """
    if car.fuel_type == "EV":
        return ()
    if car.engine_profile is None:
        return (1.0, 2.0)
    return tuple(sorted({1.0, car.engine_profile.cylinders / 2}))


def _engine_code(multiple: float) -> str:
    return f"E{multiple:g}"


def _turns_per_wheel_turn(car: BenchCar, order_code: str, gear: float | None = None) -> float:
    """How often an order repeats per wheel turn, the engine in *gear* (its top gear by default)."""
    multiple = _order_tone(order_code)[1]
    if order_code[0] == "T":
        return multiple
    shaft = multiple * car.final_drive_ratio
    if order_code[0] == "P":
        return shaft
    return shaft * (car.current_gear_ratio if gear is None else gear)


_SIM_MG_PER_COUNT = 1000.0 / 256.0  # ADXL345 full-resolution counts
_FRAME_SAMPLES = 200  # samples per simulated DATA frame (test_support.sim_pipeline)
# A slow, one-sided sync exchange on busy Wi-Fi can step a sensor clock by up to
# half its extra delay (30 ms here).
_MAX_SYNC_STEP_US = 25_000


def injected_order_mg(
    phases: tuple[ScenarioPhase, ...],
    order_code: str,
    layout: tuple[BenchSensor, ...] = SENSORS,
    car: BenchCar = DEFAULT_CAR,
) -> dict[str, float]:
    """Peak order-tone amplitude (mg, 3-axis vector) each location's sensor reads in any phase.

    In a gear that puts an engine order on a wheel or propshaft order, the
    engine's tone is that order's too, and the other way round. A sensor also
    reads the flat spot of the tyre it feels at the start of the drive and an
    engine-driven accessory turning at the order's rhythm, and its fixing's
    resonance amplifies what it reads near it.
    """
    devices = [
        SimSensor(
            name=sensor.advertised_name,
            sensor_id=make_sensor_id(index + 1),
            control_port=0,
            sample_rate_hz=800,
            frame_samples=200,
            server_host="",
            server_data_port=0,
            server_control_port=0,
            profile_name="rough_road",
            car=car.sim_car(CI_SEED),
        )
        for index, sensor in enumerate(layout)
    ]
    injected = {sensor.location_code: 0.0 for sensor in layout}
    for phase in phases:
        tones = _phase_tones(phase, order_code, car)
        apply_phase(devices, "ground-truth", phase)
        speeds = _phase_speeds_kmh(phase)
        for sensor, device in zip(layout, devices, strict=True):
            profile = PROFILE_LIBRARY[device.profile_name]
            counts = sum(
                math.hypot(*amps)
                for key, multiple, amps in profile.order_tones
                if _is_tone(key, multiple, tones)
            )
            counts *= max(profile.order_amplitude_gain(speed) for speed in speeds)
            mg = counts * device.scene_gain * device.amp_scale * _SIM_MG_PER_COUNT
            forces = [
                force
                for force in profile.order_forces
                if _is_tone(force.order_key, force.multiple, tones)
            ]
            if forces:
                forces_mg = max(_order_forces_mg(device, forces, speed) for speed in speeds)
                mg += forces_mg * device.scene_gain * device.amp_scale
            mg += _flat_spot_mg(sensor.flat_spot, car, order_code, phase.gear_ratio)
            mg += _accessory_mg(sensor.accessories, car, order_code, phase.gear_ratio)
            mg *= max(_fixing_gain(sensor.fixing, car, order_code, speed) for speed in speeds)
            injected[sensor.location_code] = max(injected[sensor.location_code], mg)
    return injected


def _order_forces_mg(device: SimSensor, forces: list[OrderForce], speed_kmh: float) -> float:
    """Level (mg, 3-axis vector) at which *device* reads *forces* at *speed_kmh*."""
    device.current_speed_kmh = speed_kmh
    return sum(math.hypot(*device.order_force_tone(force)[1]) for force in forces)


def _flat_spot_mg(
    spot: FlatSpot | None, car: BenchCar, order_code: str, gear: float | None
) -> float:
    """A fresh flat spot's level (mg, 3-axis vector) at the order: the wheel
    order it carries that turns at the order's rhythm, if any."""
    if spot is None:
        return 0.0
    turns = _turns_per_wheel_turn(car, order_code, gear)
    return sum(
        math.hypot(*spot.t1_mg) * level
        for n, level in enumerate(spot.harmonic_levels(), start=1)
        if abs(n - turns) <= _ORDER_TOLERANCE_REL * turns
    )


def _accessory_mg(
    accessories: tuple[AccessoryTone, ...], car: BenchCar, order_code: str, gear: float | None
) -> float:
    """Level (mg, 3-axis vector) of the engine-driven accessories at the order's rhythm."""
    if car.fuel_type == "EV":
        return 0.0
    turns = _turns_per_wheel_turn(car, order_code, gear)
    crank = _turns_per_wheel_turn(car, "E1", gear)
    return sum(
        math.hypot(*tone.level_mg)
        for tone in accessories
        if tone.engine_order is not None
        and abs(tone.engine_order * crank - turns) <= _ORDER_TOLERANCE_REL * turns
    )


def _fixing_gain(
    fixing: SensorFixing | None, car: BenchCar, order_code: str, speed_kmh: float
) -> float:
    """How strongly a sensor on *fixing* reads the order at *speed_kmh*: its housing's
    base-excitation transmissibility (1 for a firm one)."""
    if fixing is None or speed_kmh <= 0:
        return 1.0
    r = _order_hz(car, order_code, speed_kmh) / fixing.resonance_hz
    damping = (2.0 * fixing.damping_ratio * r) ** 2
    return math.sqrt((1.0 + damping) / ((1.0 - r * r) ** 2 + damping))


def _is_tone(key: str, multiple: float, tones: set[tuple[str, float]]) -> bool:
    """Whether a profile tone is one of *tones*: the same order, within the order tolerance
    (a wheel on a slightly smaller tire turns a little faster)."""
    base, total = _tone(key, multiple)
    return any(
        base == tone_key and abs(total - tone_multiple) <= _ORDER_TOLERANCE_REL * tone_multiple
        for tone_key, tone_multiple in tones
    )


def _phase_speeds_kmh(phase: ScenarioPhase) -> list[float]:
    """The speeds a phase drives through, a km/h apart."""
    low, high = sorted((phase.speed_start_kmh, phase.speed_end_kmh))
    return [low + step for step in range(int(high - low) + 1)] + [high]


# An order matches within 8 % of its predicted frequency.
_ORDER_TOLERANCE_REL = 0.08


def _order_hz(car: BenchCar, code: str, speed_kmh: float) -> float:
    base, multiple = _order_tone(code)
    return car.order_hz(speed_kmh)[base] * multiple


def assert_case(
    result: SimPipelineResult,
    car: BenchCar,
    expected: Expected,
    case: Case,
) -> None:
    diagnosis = result.diagnosis
    summary = (
        f"verdict={diagnosis['verdict']} level={diagnosis['confidence_level']} "
        f"source={diagnosis['source']} zone={diagnosis['zone']} "
        f"order={diagnosis['order_code']} location={diagnosis['location']} "
        f"weak={diagnosis['weak_reasons']} speed_dep={diagnosis['speed_dependence']}"
    )
    assert diagnosis["verdict"] in expected.verdicts, summary
    if diagnosis["verdict"] == "no_fault":
        assert diagnosis["source"] is None and diagnosis["zone"] is None, summary
        assert diagnosis["confidence_level"] is None, summary
        # Nothing the verdict says is not a cause is listed as one.
        assert diagnosis["order_findings"] == [], diagnosis["order_findings"]
        statuses = [check["status"] for check in diagnosis["source_checks"]]
        assert "candidate" not in statuses, diagnosis["source_checks"]
    elif expected.source is None:
        # Hedged guess only: the cause is not part of the expectation.
        assert diagnosis["confidence_level"] in expected.levels, summary
    else:
        assert diagnosis["source"] == expected.source, summary
        assert diagnosis["zone"] in expected.zones, summary
        assert diagnosis["order_code"] in expected.order_codes, summary
        assert diagnosis["confidence_level"] in expected.levels, summary
        _assert_order_frequency(diagnosis, car, case, summary)
        _assert_order_amplitude_mg(diagnosis, case, car)
    if diagnosis["verdict"] != "no_fault":
        _assert_sensor_claims(diagnosis, case, car, summary)
    if diagnosis["source"] == "wheel/tire" and diagnosis["zone"] in SPREAD_WHEEL_ZONES:
        # Spread over an axle or all four wheels: check first, never "go fix it".
        assert diagnosis["confidence_level"] != "strong", summary
    if expected.dominant_phase is not None:
        assert diagnosis["dominant_phase"] == expected.dominant_phase, summary
    if expected.speed_dependence is not None:
        assert diagnosis["speed_dependence"] == expected.speed_dependence, summary
    if expected.peak_speed_kmh is not None:
        _assert_peak_speed(diagnosis, expected.peak_speed_kmh, summary)
    _assert_spectrum_markers(diagnosis, car, case)
    assert diagnosis["conditions"]["rpm_source"] == _rpm_source(car, case)
    assert [row["code"] for row in diagnosis["conditions"]["engine_orders"]] == [
        _engine_code(multiple) for multiple in _engine_multiples(car)
    ]
    # Without measured RPM an engine order and a road-speed order at the same
    # rhythm in top gear are named together, never Strong.
    alternative = _expected_alternative(car, case, diagnosis)
    assert diagnosis.get("alternative") == alternative, summary
    if alternative is not None:
        assert diagnosis["confidence_level"] != "strong", summary
    engine_alike = _engine_alike(car, case, diagnosis["order_code"])
    if diagnosis["speed_dependence"] != "vehicle_speed":
        # Only measured RPM or a coast-down that keeps it going tells a road-speed
        # order from the engine's in the gear that puts it there: never Strong.
        assert not (engine_alike and diagnosis["confidence_level"] == "strong"), summary
        strong_alike = [
            row["order_code"]
            for row in diagnosis["order_findings"]
            if row["confidence_level"] == "strong" and _engine_alike(car, case, row["order_code"])
        ]
        assert not strong_alike, diagnosis["order_findings"]
    # Brake judder can only be judged on a drive that braked from speed.
    checked = [check["source"] for check in diagnosis["source_checks"]]
    assert checked == ["wheel/tire", "driveline", "engine", "brakes"], checked
    for check in diagnosis["source_checks"]:
        if check["status"] == "candidate" or check["reason"] in _COAST_REASONS:
            continue
        if check["reason"] == "faint_only":
            # Found only at a healthy car's level: the no-fault verdict says so.
            assert diagnosis["verdict"] == "no_fault", diagnosis["source_checks"]
            continue
        expected_check = _expected_check(
            check["source"],
            car,
            case,
            engine_alike=engine_alike,
            candidate=diagnosis["source"],
            alternative=alternative,
        )
        assert (check["status"], check["reason"]) == expected_check, diagnosis["source_checks"]
    _assert_sensor_identity(result)
    _assert_speed_breakdown(result, case)
    _assert_raw_backed(result, case)
    _assert_raw_capture_on_one_clock(result)
    _assert_report_view(result, diagnosis, expected, case, car)
    _assert_felt(diagnosis, case, car)
    if diagnosis["verdict"] == "weak_evidence":
        assert expected.weak_reasons <= set(diagnosis["weak_reasons"]), summary
        assert len(result.report.owner.reasons) == len(diagnosis["weak_reasons"]) > 0
    if diagnosis["verdict"] == "fault":
        _assert_speed_chart(result, diagnosis, car, case, expected)


def _assert_sensor_claims(diagnosis: dict, case: Case, car: BenchCar, summary: str) -> None:
    """A corner or an axle is named only where the sensors could compare them.

    One wheel sensor feels a fault at any wheel, strongest where it sits; with
    one sensor nothing is compared at all, and the report says so.
    """
    source, zone = diagnosis["source"], diagnosis["zone"]
    axles = {"front_axle", "rear_axle"}
    if source == "wheel/tire" and not case.corners_compared:
        assert zone not in WHEEL_ZONES | axles | {"all_wheels"}, summary
    if source == "brakes" and not case.axles_compared:
        assert zone is None, summary
    if source == "driveline" and not case.axles_compared:
        # Where the drive layout puts the shaft: the driven axle without a propshaft.
        assert zone not in axles or (car.drive_layout == "FWD" and zone == "front_axle"), summary
    if len(case.layout) == 1:
        assert "single_sensor" in diagnosis["weak_reasons"], summary
        assert "spread_across_locations" not in diagnosis["weak_reasons"], summary


def _rpm_source(car: BenchCar, case: Case) -> str:
    """An EV has no engine RPM; otherwise it is the OBD's, or estimated from speed in top gear."""
    if car.fuel_type == "EV":
        return "none"
    return "measured" if case.obd_rpm else "estimated_top_gear"


def _engine_alike(car: BenchCar, case: Case, order_code: str | None) -> bool:
    """Whether some gear puts an engine order on this wheel or propshaft order.

    Without measured RPM the drive may have been in any gear: in gear ``g`` the
    engine's ``m``-th order repeats ``m * g * final drive`` times per wheel
    turn, and a lower gear has a higher ratio than the top gear.
    """
    if case.obd_rpm or order_code is None or order_code[0] == "E":
        return False
    per_wheel_turn = _turns_per_wheel_turn(car, order_code)
    lowest_gear = car.current_gear_ratio * (1.0 - _ORDER_TOLERANCE_REL)
    return any(
        per_wheel_turn / (multiple * car.final_drive_ratio) >= lowest_gear
        for multiple in _engine_multiples(car)
    )


def _expected_alternative(car: BenchCar, case: Case, diagnosis: dict) -> dict | None:
    """The other order at the diagnosed one's rhythm in top gear, when nothing told them apart.

    RPM estimated from the speed puts the engine in top gear: an engine order
    within the order tolerance of a wheel or propshaft order there is the same
    peaks. Measured RPM or a neutral coast-down that decided tells them apart.
    """
    code = diagnosis["order_code"]
    if (
        diagnosis["verdict"] == "no_fault"
        or code is None
        or case.obd_rpm
        or diagnosis["speed_dependence"] is not None
        or not car.final_drive_entered
    ):
        return None
    engine_codes = [_engine_code(multiple) for multiple in _engine_multiples(car)]
    others = ["T1", "T2", "P1", "P2"] if code[0] == "E" else engine_codes
    turns = _turns_per_wheel_turn(car, code)
    alike = []
    for other in others:
        other_turns = _turns_per_wheel_turn(car, other)
        engine_turns = turns if code[0] == "E" else other_turns
        if abs(other_turns - turns) <= _ORDER_TOLERANCE_REL * engine_turns:
            alike.append((abs(other_turns - turns), other))
    if not alike:
        return None
    other = min(alike)[1]
    return {"source": _ORDER_SOURCES[other[0]], "order_code": other}


def _expected_check(
    source: str,
    car: BenchCar,
    case: Case,
    *,
    engine_alike: bool,
    candidate: str,
    alternative: dict | None = None,
) -> tuple[str, str]:
    """How a source the run did not blame is checked off.

    The bench car's references are the user's own and the simulator's speed is
    the true speed, so wheels and driveline are ruled out outright, unless the
    car has no final drive to place the driveline orders. An engine no-match on
    RPM estimated in top gear is never a plain "ruled out", and is no test at
    all when some gear puts an engine order on the diagnosed one; an EV has no
    engine. Brake judder can only be judged on a drive that braked from speed
    (an EV or PHEV may have braked on regeneration alone, so only with a hedge),
    and a wheel order heard only while braking is the brakes, not a wheel. The
    source the diagnosis names as the other possible cause is not told apart.
    """
    if alternative is not None and source == alternative["source"]:
        return ("not_testable", "same_rhythm_as_candidate")
    if source == "brakes" and not case.brakes_firmly:
        return ("not_testable", "no_braking")
    if source == "brakes" and car.fuel_type in ("EV", "PHEV"):
        # Regenerative braking may have slowed the car without the discs.
        return ("ruled_out_estimated", "regen_braking")
    if source == "wheel/tire" and candidate == "brakes":
        return ("ruled_out", "only_while_braking")
    if source == "engine":
        if car.fuel_type == "EV":
            return ("not_applicable", "electric_car")
        if engine_alike:
            return ("not_testable", "same_rhythm_as_candidate")
        if not case.obd_rpm:
            return ("ruled_out_estimated", "top_gear_assumed")
    elif source == "driveline" and not car.final_drive_entered:
        return ("not_testable", "no_drive_reference")
    return ("ruled_out", "no_matching_order")


def _assert_order_amplitude_mg(diagnosis: dict, case: Case, car: BenchCar) -> None:
    """The first location's mg is the peak of the tone the simulator injected there.

    It is the order's tracked level (the band power over the local floor at its
    line, averaged over the windows at the speeds it was heard and read over
    the line's sweep while the speed changes) shown as the peak of a tone, the
    three axes as a vector: the scale of the injected levels. A sweep spreads
    the tone and the road's floor partly hides a faint one, so it reads up to
    the injected peak (0.25-1.05x on the CI seed); the level unconverted is
    off by 3.7x.
    """
    assert diagnosis["amplitude_basis"] == "order"
    strongest = diagnosis["location_amplitudes"][0]
    code = location_code_for_label(strongest["location"])
    injected = injected_order_mg(case.phases, diagnosis["order_code"], case.sensors(), car)[code]
    assert injected > 0, (strongest, diagnosis["order_code"])
    assert injected / 10.0 <= strongest["amplitude_mg"], (strongest, injected)
    fixing = case.fixings.get(code)
    if fixing is None or fixing.rattle_g is None:
        # A rattling sensor's landings add broadband energy to every band.
        assert strongest["amplitude_mg"] <= 1.25 * injected, (strongest, injected)


def _assert_felt(diagnosis: dict, case: Case, car: BenchCar) -> None:
    """The causes are ranked by what the simulator injected where the occupants sit.

    The felt reference is the layout's sensor nearest the occupants (a seat,
    then the trunk, then the propshaft tunnel), unless that sensor lost frames.
    A cause the reference measures has an order injected there, and none it
    measures got more than twice as much injected there as the first. A
    no-fault run lists no cause.
    """
    felt = diagnosis["felt"]
    if diagnosis["verdict"] == "no_fault":
        assert felt["causes"] == [], felt
    sensors = case.sensors()
    present = {sensor.location_code for sensor in sensors}
    nearest = next((code for code in FELT_LOCATIONS if code in present), None)
    if felt["reference"] is None:
        # A sensor that lost frames may have no order levels to read.
        assert (
            nearest is None or nearest in case.frame_loss or felt["fallback"] == "no_order_levels"
        ), felt
        return
    assert location_code_for_label(felt["reference"]) == nearest, felt
    injected = [
        math.hypot(
            *(
                injected_order_mg(case.phases, code, sensors, car)[nearest]
                for code in row["order_codes"]
            )
        )
        for row in felt["causes"]
        if row["level_mg"] > 0
    ]
    assert all(mg > 0 for mg in injected), (felt, injected)
    assert all(mg <= 2.0 * injected[0] for mg in injected), (felt, injected)
    # One injected tone is one cause there: an engine order the drive's gear
    # puts on a wheel order is one line, never counted for both.
    tones = [
        {
            tone
            for code in row["order_codes"]
            for phase in case.phases
            for tone in _phase_tones(phase, code, car)
        }
        for row in felt["causes"]
        if row["level_mg"] > 0
    ]
    for index, own in enumerate(tones):
        assert all(own.isdisjoint(other) for other in tones[index + 1 :]), felt


def _phase_tones(phase: ScenarioPhase, order_code: str, car: BenchCar) -> set[tuple[str, float]]:
    """The simulator tones at *order_code* in *phase*: its own, and those of the
    engine or road-speed orders the phase's gear puts on it (the car's own gear
    unless the phase names one)."""
    tones = {_order_tone(order_code)}
    if car.fuel_type == "EV" or not car.final_drive_entered:
        return tones
    turns = _turns_per_wheel_turn(car, order_code, phase.gear_ratio)
    engine_codes = [_engine_code(multiple) for multiple in _engine_multiples(car)]
    others = ["T1", "T2", "P1", "P2"] if order_code[0] == "E" else engine_codes
    for other in others:
        other_turns = _turns_per_wheel_turn(car, other, phase.gear_ratio)
        if abs(other_turns - turns) <= _ORDER_TOLERANCE_REL * turns:
            tones.add(_order_tone(other))
    return tones


def injected_sweep_kmh(
    phases: tuple[ScenarioPhase, ...],
    order_code: str,
    car: BenchCar,
    *,
    visible_from_kmh: float = 0.0,
    flat_spot: FlatSpot | None = None,
) -> float:
    """Widest steady speed sweep (km/h, over 8 s or more) while the order's tone was injected.

    Only the part of a sweep above *visible_from_kmh* counts: below it the
    order's tone is under the lowest frequency the analysis looks at. A
    *flat_spot* shakes at its wheel orders, and at what turns at their rhythm,
    through the whole drive.
    """
    return max(
        (
            max(phase.speed_end_kmh, phase.speed_start_kmh)
            - max(min(phase.speed_end_kmh, phase.speed_start_kmh), visible_from_kmh)
            for phase in phases
            if phase.duration_s >= 8.0
            and (
                _flat_spot_mg(flat_spot, car, order_code, phase.gear_ratio) > 0
                or any(
                    _is_tone(key, multiple, _phase_tones(phase, order_code, car))
                    for override in phase.overrides
                    for key, multiple in _order_keys(PROFILE_LIBRARY[override.profile_name])
                )
            )
        ),
        default=0.0,
    )


def _assert_speed_chart(
    result: SimPipelineResult, diagnosis: dict, car: BenchCar, case: Case, expected: Expected
) -> None:
    """Amplitude vs speed is charted when the fault was swept over a speed range."""
    chart = result.report.mechanic.speed_chart
    order_code = diagnosis["order_code"]
    # A wheel order at walking pace is far below the analysed band (5 Hz and up).
    visible_from = MIN_ANALYSIS_FREQ_HZ / (_order_hz(car, order_code, 100.0) / 100.0)
    span = injected_sweep_kmh(
        case.phases,
        order_code,
        car,
        visible_from_kmh=visible_from,
        flat_spot=next(iter(case.flat_spots.values()), None),
    )
    if span >= 40.0:
        assert chart is not None, span
        assert [series.strongest for series in chart.series][:1] == [True]
        if expected.dominant_corner:
            # The highlighted curve is the faulty corner's, the loudest one.
            peaks = [max(amp for _speed, amp in series.points) for series in chart.series]
            assert peaks[0] == max(peaks), (chart.series[0].label, peaks)


def _assert_peak_speed(diagnosis: dict, band_kmh: tuple[float, float], summary: str) -> None:
    """The report names the speeds where the order shakes hardest.

    The description's speed (the median matched speed in the loudest 10 km/h
    band) sits within half a band of it, and the top of the strongest
    location's amplitude-vs-speed curve (5 km/h bins) within half a bin.
    """
    low, high = band_kmh
    assert low - 5.0 <= diagnosis["reference_speed_kmh"] <= high + 5.0, summary
    strongest = diagnosis["location_amplitudes"][0]["location"]
    curve = [
        (point["amplitude_mg"], point["speed_kmh"])
        for point in diagnosis["amplitude_vs_speed"]
        if point["location"] == strongest
    ]
    assert curve, diagnosis["amplitude_vs_speed"]
    peak_kmh = max(curve)[1]
    assert low - 2.5 <= peak_kmh <= high + 2.5, (peak_kmh, curve)


def _assert_order_frequency(diagnosis: dict, car: BenchCar, case: Case, summary: str) -> None:
    """The reported frequency follows the order at the reported speed (own tire/ratio math).

    Spectra average ~2.5 s, so on a speed ramp the measured Hz per km/h lags by a
    few percent; a wrong order or tire size is off by 10 % or more. An engine
    order may sit in any gear the drive used.
    """
    speed = diagnosis["reference_speed_kmh"]
    frequency = diagnosis["frequency_hz"]
    assert speed is not None and frequency is not None, summary
    gears = {car.current_gear_ratio} | {
        phase.gear_ratio for phase in case.phases if phase.gear_ratio is not None
    }
    expected_hz = [
        _order_hz(replace(car, current_gear_ratio=gear), diagnosis["order_code"], speed)
        for gear in sorted(gears)
    ]
    assert any(frequency == pytest.approx(hz, rel=0.06) for hz in expected_hz), summary


def _assert_spectrum_markers(diagnosis: dict, car: BenchCar, case: Case) -> None:
    """The spectrum marks each order the car's references place, and no other.

    Without a final drive no propshaft or motor order is placed; an EV has no
    engine orders; measured RPM places them in whatever gear the car was in.
    """
    spectrum = diagnosis["spectrum"]
    if spectrum is None:
        return
    markers = spectrum["order_markers"]
    # A wheel sensor's wheel orders turn with its own axle's tires; the
    # propshaft with the rear's (the speed reference).
    axle = wheel_axle(spectrum["location"])
    low = car.wheel_hz(spectrum["speed_min_kmh"], axle)
    high = car.wheel_hz(spectrum["speed_max_kmh"], axle)
    assert low * 0.98 <= markers["T1"] <= high * 1.02, markers
    assert markers["T2"] == pytest.approx(2.0 * markers["T1"], rel=1e-6)
    engine_markers = {code for code in markers if code.startswith("E")}
    if not car.final_drive_entered:
        assert not {"P1", "P2"} & set(markers) and not engine_markers, markers
        return
    rear_wheel = markers["T1"] * car.tire_circumference_m(axle) / car.tire_circumference_m()
    assert markers["P1"] == pytest.approx(car.final_drive_ratio * rear_wheel, rel=1e-6)
    assert markers["P2"] == pytest.approx(2.0 * markers["P1"], rel=1e-6)
    # The engine's own orders: E1 and its firing rhythm (E1/E2 when not known).
    multiples = _engine_multiples(car)
    assert engine_markers == {_engine_code(multiple) for multiple in multiples}, markers
    if not multiples:
        return
    if not case.obd_rpm:
        assert markers["E1"] == pytest.approx(car.current_gear_ratio * markers["P1"], rel=1e-6)
    for multiple in multiples:
        code = _engine_code(multiple)
        assert markers[code] == pytest.approx(multiple * markers["E1"], rel=1e-6)


def assert_loose_mount_warnings(result: SimPipelineResult, case: Case) -> None:
    """The report says a sensor may be loose when it turned on its fixing, never when it held."""
    warnings = " ".join(result.report.quality.warnings)
    for location, turn_deg in result.mount_turn_deg.items():
        warning = f"The {tr('en', f'LOC_{location.upper()}')} sensor may be loosely mounted"
        if location in case.loose_mounts:
            assert warning in warnings, (location, turn_deg, warnings)
        elif turn_deg < UNNOTICED_TURN_DEG:
            assert warning not in warnings, (location, turn_deg, warnings)
    # The quality table says so in a row of its own whenever a sensor is named loose.
    mounting = [
        check.passed for check in result.report.quality.checks if check.label == "Sensor mounting"
    ]
    assert mounting == ([False] if "sensor may be loosely mounted" in warnings else []), mounting
    # A run with no fault names the loose sensor with its verdict: it can hide a fault.
    if result.diagnosis["verdict"] == "no_fault":
        page_one = result.report.owner.description
        for location in case.loose_mounts:
            assert tr("en", f"LOC_{location.upper()}") in page_one, page_one
        hidden = "a loose sensor can hide a fault" in page_one
        assert hidden == ("sensor may be loosely mounted" in warnings), page_one
        assert (result.report.owner.tone == "caution") == hidden, result.report.owner.tone


def _assert_sensor_identity(result: SimPipelineResult) -> None:
    """Persisted rows join each MAC to the location it was given, never to its name."""
    by_sensor: dict[str, set[tuple[str, str]]] = {}
    for batch in result.history_db.iter_run_samples(result.run_id, batch_size=2048):
        for row in batch:
            by_sensor.setdefault(row.sensor_id, set()).add((row.sensor_name, row.location))
    expected = {sensor_id: code for code, sensor_id in result.sensor_ids.items()}
    assert set(by_sensor) == set(expected)
    for sensor_id, seen in by_sensor.items():
        assert {location for _name, location in seen} == {expected[sensor_id]}
        assert all(name and name != sensor_id for name, _location in seen)


def _assert_speed_breakdown(result: SimPipelineResult, case: Case) -> None:
    """The per-speed breakdown counts every moving sample and no standstill one."""
    speeds = [
        row.speed_kmh
        for batch in result.history_db.iter_run_samples(result.run_id, batch_size=2048)
        for row in batch
    ]
    standstill = sum(1 for speed in speeds if speed == 0)
    assert (standstill > 0) is case.stands_still, standstill
    breakdown = result.analysis.payload["speed_breakdown"]
    assert sum(row["count"] for row in breakdown) == len(speeds) - standstill, breakdown


def assert_frame_integrity(result: SimPipelineResult, *, lossy: bool) -> None:
    """Frame integrity warns on lost frames and on raw replay that did not cover the run.

    It never reads "no sensor data was lost" next to the replay-coverage warning.
    """
    checks = {check.label: check for check in result.report.quality.checks}
    frame_integrity = checks["Frame integrity"]
    codes = {warning["code"] for warning in result.analysis.payload["warnings"]}
    incomplete = lossy or "raw_replay_coverage_incomplete" in codes
    assert frame_integrity.passed is not incomplete, frame_integrity
    assert frame_integrity.state == ("Check" if incomplete else "OK"), frame_integrity
    if lossy:
        assert "dropped frames" in frame_integrity.detail
    elif incomplete:
        assert "The raw capture did not cover the whole run" in frame_integrity.detail
    if incomplete:
        assert not result.report.quality.all_passed


def _assert_raw_capture_on_one_clock(result: SimPipelineResult) -> None:
    """Each sensor's raw chunks sit on its own continuous sample clock.

    The simulated sensors sample without pause, so consecutive raw chunks are a
    whole number of frames apart (more than one where frames were lost), give or
    take a clock-sync correction. A chunk stamped on another clock (bare device
    time, seconds off at car start) breaks that.
    """
    capture = result.history_db.load_raw_capture(result.run_id)
    assert capture is not None
    for sensor in capture.sensors:
        frame_us = 1_000_000.0 * _FRAME_SAMPLES / sensor.manifest.sample_rate_hz
        starts = sorted(sensor.chunks.t0_us.tolist())
        for previous, current in zip(starts, starts[1:], strict=False):
            frames = (current - previous) / frame_us
            off_us = abs(frames - round(frames)) * frame_us
            assert round(frames) >= 1 and off_us < _MAX_SYNC_STEP_US, (
                sensor.manifest.sensor_id,
                previous,
                current,
            )


def _assert_raw_backed(result: SimPipelineResult, case: Case) -> None:
    """Analysis replays the raw capture wherever the sensor clocks were synced.

    On a clean network every recorded row is replayed from raw samples (rows
    whose spectrum reaches back before the start are not recorded at all).
    """
    metadata = result.analysis.payload["analysis_metadata"]
    assert isinstance(metadata, dict)
    raw_backed, total = metadata["raw_backed_sample_count"], metadata["total_sample_count"]
    assert isinstance(raw_backed, int) and isinstance(total, int)
    if case.clean_network:
        assert metadata["raw_capture_mode"] == "raw_backed", metadata
        assert raw_backed == total, metadata
    assert metadata["raw_capture_mode"] in {"raw_backed", "partial_raw_backed"}, metadata
    if case.frame_loss:
        # A lossy sensor's frame gaps leave most of its rows to the stored
        # summaries; the other sensors' rows replay from raw samples.
        intact = sum(1 for sensor in case.sensors() if not sensor.frame_loss) / len(case.layout)
        assert raw_backed >= 0.75 * intact * total, metadata
        return
    if case.car_start:
        # Chunks stamped on bare device time before the sync are not captured, so
        # each sensor's raw timeline starts at its first synced chunk; only the
        # first seconds (sync plus one FFT window) replay from the summaries.
        assert raw_backed >= 0.6 * total, metadata
    else:
        assert raw_backed >= 0.85 * total, metadata
    assert metadata["raw_replay_sample_rate_unverified_sensor_count"] == 0
    assert metadata["raw_replay_timing_fallback_count"] == 0


_ENGINE_TOP_GEAR_LINE = (
    "Engine: no match with the engine orders estimated for top gear; lower gears were not checked"
)
_MOTOR_NO_RATIO_LINE = "Electric motor: not testable: no reduction ratio"
_ENGINE_SAME_RHYTHM_TEXT = (
    "Without measured engine RPM this can also be the engine: in some gear it turns at this"
    " same rhythm."
)
# A diagnosis that names a second cause at the same rhythm says so.
_HEDGE_TEXT = "Without measured engine RPM it cannot be told apart from"
_COAST_REASONS = ("stayed_in_neutral", "stopped_in_neutral")
_SPEED_SOURCE_TEXT = {"gps": "GPS", "obd2": "OBD"}
_SOURCE_NAMES_EN = {
    "wheel/tire": "Wheels/tires",
    "driveline": "Driveline",
    "engine": "Engine",
    "brakes": "Brakes",
}
# An EV's driveline is its electric drive unit.
_EV_SOURCE_NAMES_EN = {**_SOURCE_NAMES_EN, "driveline": "Electric motor"}
# Brake judder sends the owner to the brake discs on the axle that judders.
_BRAKE_DISCS = {
    "front_axle": ("front brake discs", "remschijven voor"),
    "rear_axle": ("rear brake discs", "remschijven achter"),
}

# What the owner is told to have checked, per diagnosed order.
_NEXT_STEP_KEYWORDS = {"T1": "balanced", "T2": "out-of-round"}
# Every engine order sends the owner to the engine and gearbox mounts.
_ENGINE_NEXT_STEP_KEYWORD = "mounts"
_EV_NEXT_STEP_KEYWORDS = {**_NEXT_STEP_KEYWORDS, "P1": "drive unit"}
# A driveline fault's advice follows the drive layout: a car without a propshaft
# is sent to its gearbox output shaft; without a layout the propshaft advice
# stays and the report says the layout was not given.
_DRIVELINE_NEXT_STEP = {
    "FWD": ("gearbox output shaft",),
    "RWD": ("propshaft",),
    "AWD": ("front propshaft", "propshaft to the rear axle"),
    None: ("propshaft", "drive layout was not given"),
}
_DRIVE_LAYOUT_TEXT = {
    "FWD": "front-wheel drive",
    "RWD": "rear-wheel drive",
    "AWD": "all-wheel drive",
    None: "not provided",
}


def _assert_report_view(
    result: SimPipelineResult, diagnosis: dict, expected: Expected, case: Case, car: BenchCar
) -> None:
    # The mechanic's worksheet lists each order once; where it was strongest is
    # in the per-location table.
    worksheet_orders = [row.order for row in result.report.mechanic.worksheet]
    assert len(worksheet_orders) == len(set(worksheet_orders)), worksheet_orders
    if case.obd_rpm:
        # Measured RPM tells the engine's tone from a road-speed order it passes
        # in one gear: the worksheet lists only orders the drive really carried.
        carried = {
            _tone(key, multiple)[0]
            for phase in case.phases
            for override in phase.overrides
            for key, multiple in _order_keys(PROFILE_LIBRARY[override.profile_name])
        }
        listed = {row["order_code"] for row in diagnosis["order_findings"]}
        uncarried = {code for code in listed if _order_tone(code)[0] not in carried}
        assert uncarried == set(), f"not in the drive: {sorted(uncarried)} of {sorted(listed)}"
    owner = result.report.owner
    assert owner.verdict == diagnosis["verdict"]
    assert owner.level == diagnosis["confidence_level"]
    conditions = {fact.label: fact.value for fact in result.report.mechanic.conditions}
    assert conditions["Speed source"] == _SPEED_SOURCE_TEXT[case.speed_source], conditions
    engine_check = next(c for c in diagnosis["source_checks"] if c["source"] == "engine")
    electric = car.fuel_type == "EV"
    if not electric:
        layout_text = _DRIVE_LAYOUT_TEXT[car.drive_layout]
        assert conditions["Drive layout"].startswith(layout_text), conditions
    if car.drive_layout == "FWD":
        assert propshaft_mentions(report_view_texts(result.report)) == []
    if car.drive_layout is not None:
        # Drive shafts and CV joints turn at wheel speed, never at a driveline order.
        assert wheel_speed_part_mentions(report_view_texts(result.report)) == []
    if electric and not car.final_drive_entered:
        # The motor's own ratio is missing, not a final drive.
        assert _MOTOR_NO_RATIO_LINE in result.report.mechanic.ruled_out
    # The owner is told when the engine could not be told apart from the cause:
    # by name when it turns at the same rhythm in top gear.
    alternative = diagnosis.get("alternative")
    same_rhythm = engine_check["reason"] == "same_rhythm_as_candidate" and alternative is None
    assert (_ENGINE_SAME_RHYTHM_TEXT in owner.description) is same_rhythm, owner.description
    assert (_HEDGE_TEXT in owner.description) is (alternative is not None), owner.description
    if alternative is not None:
        cause = owner.headline if diagnosis["verdict"] == "fault" else owner.candidate
        assert cause is not None and f"({alternative['order_code']})" in cause, cause
    # The engine the run tested: its layout and firing order when known.
    if electric:
        assert "Engine" not in conditions, conditions
    elif car.engine_profile is None:
        assert conditions["Engine"] == "not known: E1 and E2 tested", conditions
    else:
        firing = _engine_code(car.engine_profile.cylinders / 2)
        assert conditions["Engine"].endswith(f"fires at {firing}"), conditions
    # A known engine's firing rhythm is analysed; without one a six's is not.
    never = next((item for item in owner.not_covered if item.startswith("Never analysed")), None)
    if never is not None:
        assert ("six-cylinder" in never) is (car.engine_profile is None and not electric), never
    if engine_check["reason"] == "top_gear_assumed":
        # The workshop is told the engine check assumed top gear.
        assert _ENGINE_TOP_GEAR_LINE in result.report.mechanic.ruled_out
    if diagnosis["verdict"] == "no_fault":
        # A strong shake that no order explains is reported as found, not as
        # nothing found; a healthy car's road noise is not significant.
        nothing_found = owner.headline == "No significant vibration found"
        if expected.unexplained_vibration:
            assert not nothing_found, owner.headline
            assert owner.headline == _UNEXPLAINED_HEADLINE_EN, owner.headline
        else:
            assert nothing_found, owner.headline
        assert owner.diagram.zone is None
        # What the drive did not cover: without measured engine RPM the engine was
        # untested or checked in top gear only, and a drive that never went below
        # 40 km/h says so.
        not_covered = owner.not_covered
        engine_gap = any(item.startswith("Engine: ") for item in not_covered)
        assert engine_gap is (_rpm_source(car, case) == "estimated_top_gear"), not_covered
        lowest_kmh = min(min(p.speed_start_kmh, p.speed_end_kmh) for p in case.phases)
        below = any(item.startswith("Speeds below") for item in not_covered)
        assert below is (lowest_kmh >= 40.0), not_covered
        # A coast-down is not braking: without firm braking from speed the report
        # says brake judder was not checked. An EV or PHEV may have stopped on
        # regeneration alone, so its brake check stays open either way.
        braking_gap = [item for item in not_covered if "brak" in item.lower()]
        regen = car.fuel_type in ("EV", "PHEV")
        assert bool(braking_gap) is (regen or not case.brakes_firmly), not_covered
        return
    cause_text = owner.headline if diagnosis["verdict"] == "fault" else owner.candidate
    assert cause_text is not None
    zone_text = ZONE_TEXT_EN.get(diagnosis["zone"])
    if diagnosis["source"] == "wheel/tire":
        # Both wheels of an axle are named as wheels, not as the axle.
        zone_text = WHEEL_AXLE_TEXT_EN.get(diagnosis["zone"], zone_text)
    if zone_text is not None:
        assert zone_text in cause_text, cause_text
    unlocated_wheel = diagnosis["source"] == "wheel/tire" and not case.corners_compared
    if unlocated_wheel:
        not_pinned, felt_at, mount_sensors = UNLOCATED_WHEEL_TEXT["en"]
        assert not_pinned in cause_text, cause_text
        felt_where = (
            ONLY_WHEEL_SENSOR_TEXT["en"]
            if diagnosis["zone"] is None
            else felt_at.format(CABIN_TEXT[diagnosis["zone"]][0])
        )
        assert felt_where in cause_text, cause_text
        advice = owner.next_step if diagnosis["verdict"] == "fault" else " ".join(owner.recapture)
        assert mount_sensors in advice, advice
    assert owner.diagram.zone == diagnosis["zone"]
    level_words = {"strong": "Strong", "moderate": "Moderate", "weak": "Weak"}
    assert owner.level_word == level_words[diagnosis["confidence_level"]]
    # Page 2 marks the diagnosed order at the level page 1 gives it.
    diagnosed_levels = [row.level for row in result.report.mechanic.worksheet if row.diagnosed]
    assert diagnosed_levels == [owner.level_word], diagnosed_levels
    if (diagnosis["zone"], diagnosis["confidence_level"]) == ("all_wheels", "moderate") and (
        diagnosis["speed_dependence"] is None
    ):
        # Swapping axles moves nothing when all four wheels carry it.
        assert owner.confirm is not None and "coast" in owner.confirm, owner.confirm
    rows = [row for row in diagnosis["location_amplitudes"] if row["amplitude_mg"] is not None]
    strongest = [marker for marker in owner.diagram.markers if marker.strongest]
    assert len(strongest) == 1 and rows
    assert strongest[0].value.endswith(" mg")
    if diagnosis["verdict"] == "fault":
        # The diagnosed source is never listed among the sources ruled out.
        source_name = (_EV_SOURCE_NAMES_EN if electric else _SOURCE_NAMES_EN).get(
            diagnosis["source"]
        )
        ruled_out = result.report.mechanic.ruled_out
        assert not any(line.startswith(f"{source_name}:") for line in ruled_out), ruled_out
        assert owner.verify is not None
        assert f"{diagnosis['order_code']} " in owner.verify
        assert owner.verify.rstrip(".").endswith("mg today")
        if diagnosis["source"] == "brakes":
            # The brake discs, not a wheel to balance.
            assert _BRAKE_DISCS[diagnosis["zone"]][0] in owner.next_step, owner.next_step
            assert "balance" not in owner.next_step, owner.next_step
        elif diagnosis["source"] == "driveline" and not electric:
            # The parts to check follow the drive layout.
            for keyword in _DRIVELINE_NEXT_STEP[car.drive_layout]:
                assert keyword in owner.next_step, owner.next_step
        else:
            code = diagnosis["order_code"]
            keyword = (_EV_NEXT_STEP_KEYWORDS if electric else _NEXT_STEP_KEYWORDS).get(
                code, _ENGINE_NEXT_STEP_KEYWORD if code and code[0] == "E" else None
            )
            if keyword is not None and not unlocated_wheel:
                assert keyword in owner.next_step, owner.next_step
    if expected.dominant_corner and diagnosis["verdict"] == "fault":
        corner = ZONE_TEXT_EN[diagnosis["zone"]]
        # The order's own level at the next sensor can read nothing over its floor
        # (a corner's imbalance does not reach the other knuckles over their road
        # noise): then there is no ratio to state, only where it is measurable.
        # Over a short stretch on a rough road no sensor's level may stand out
        # of the road's scatter: then only the matched peaks place the corner,
        # strongest, with no ratio either.
        assert (
            f"stronger at the {corner} than at the next sensor" in owner.description
            or f"measurable only at the {corner}," in owner.description
            or f"strongest at the {corner}," in owner.description
        ), owner.description


def assert_pdf_text(result: SimPipelineResult, case: Case, car: BenchCar) -> None:
    verdict = result.diagnosis["verdict"]
    unlocated_wheel = result.diagnosis["source"] == "wheel/tire" and not case.corners_compared
    for lang, headline in zip(("en", "nl"), _PDF_HEADLINES[verdict], strict=True):
        view = build_report_view(result.analysis.payload, result.metadata, lang=lang)
        reader = PdfReader(io.BytesIO(render_report_pdf(view)))
        pages = [" ".join((page.extract_text() or "").split()).lower() for page in reader.pages]
        assert len(pages) >= 2
        assert headline in pages[0], pages[0][:300]
        # Dutch reports write decimals with a comma (2,9 mg), English with a point.
        decimal_mg = re.compile(r"\d([.,])\d\s?mg")
        assert {match.group(1) for page in pages for match in decimal_mg.finditer(page)} <= (
            {","} if lang == "nl" else {"."}
        )
        # Levels only, never a confidence percentage (page 1 is the owner page).
        assert "%" not in pages[0]
        if unlocated_wheel:
            not_pinned, felt_at, mount_sensors = UNLOCATED_WHEEL_TEXT[lang]
            zone = result.diagnosis["zone"]
            felt_where = (
                ONLY_WHEEL_SENSOR_TEXT[lang]
                if zone is None
                else felt_at.format(CABIN_TEXT[zone][lang == "nl"])
            )
            for text in (not_pinned, felt_where, mount_sensors):
                assert text in pages[0], (text, pages[0][:400])
        if verdict == "fault":
            assert view.owner.next_step.lower()[:40] in pages[0]
            assert view.owner.verify is not None
        if result.diagnosis["source"] == "brakes":
            discs = _BRAKE_DISCS[result.diagnosis["zone"]][lang == "nl"]
            assert discs in pages[0], pages[0][:400]
        if car.drive_layout == "FWD":
            assert propshaft_mentions(pages) == []
        workshop = " ".join(pages[1:])
        for chart in (view.mechanic.spectrum, view.mechanic.speed_chart):
            if chart is not None:
                # PDF text extraction turns the non-breaking space before units into a space.
                assert " ".join(chart.title.lower().split()) in workshop, chart.title
