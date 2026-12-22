"""History's checked / couldn't-check lists and car references, in the PDF's words."""

from __future__ import annotations

from typing import Any, cast

from vibesensor.report.source_checks import HistoryChecks, build_history_checks
from vibesensor.report.wording import Fact
from vibesensor.summary.contracts import AnalysisSummary

_BASE_CONDITIONS: dict[str, Any] = {
    "fuel_type": None,
    "propshaft": None,
    "drive_layout": None,
    "rpm_source": "none",
    "engine_profile": None,
    "engine_orders": [],
    "tire_circumference_m": None,
    "tire_provenance": "missing",
    "final_drive_ratio": None,
    "final_drive_provenance": "missing",
    "gear_ratio": None,
    "gear_ratio_provenance": "missing",
}


def _checks(
    source_checks: list[dict[str, Any]],
    *,
    lang: str = "en",
    speed_unit: str = "kmh",
    **conditions: Any,
) -> HistoryChecks:
    diagnosis = {
        "source_checks": source_checks,
        "conditions": {**_BASE_CONDITIONS, **conditions},
    }
    return build_history_checks(
        cast(AnalysisSummary, {"diagnosis": diagnosis}), lang=lang, speed_unit=speed_unit
    )


def _check(source: str, status: str, reason: str | None = None) -> dict[str, Any]:
    return {"source": source, "status": status, "reason": reason}


def test_it_lists_what_the_run_checked_and_couldnt_and_the_car_references() -> None:
    source_checks = [
        _check("wheel/tire", "ruled_out", "no_matching_order"),
        _check("driveline", "ruled_out_estimated", "estimated_final_drive"),
        _check("engine", "not_testable", "no_engine_reference"),
    ]
    checks = _checks(
        source_checks,
        tire_circumference_m=1.984,
        tire_provenance="user_confirmed",
        final_drive_ratio=3.15,
        final_drive_provenance="family_default",
    )
    assert checks == HistoryChecks(
        checked_title="Checked",
        checked=(
            Fact("Wheels/tires", "no once- or twice-per-wheel-turn vibration found"),
            Fact(
                "Driveline",
                "checked only against a car-library estimate of the final drive, so not "
                "conclusive — enter the exact ratio if you know it.",
            ),
        ),
        not_checked_title="Couldn't check",
        not_checked=(
            Fact(
                "Engine",
                "no engine RPM — connect an OBD-II adapter, or add the top-gear ratio to the "
                "car (optional).",
            ),
        ),
        not_applicable_title="Not applicable",
        not_applicable=(),
        references_title="Car references",
        references=(
            Fact("Powertrain", "not provided; analyzed as a car with a combustion engine"),
            Fact(
                "Drive layout",
                "not provided; driveline advice assumes a propshaft to the rear axle",
            ),
            Fact("Tire size", "circumference 1.984 m (entered by you)"),
            Fact("Final drive", "3.15 (car library, model-family estimate)"),
            Fact("Top gear ratio", "not provided"),
            Fact("Engine", "not known: E1 and E2 tested"),
            Fact("Engine RPM", "not available"),
        ),
    )
    dutch = _checks(
        source_checks, lang="nl", final_drive_ratio=3.15, final_drive_provenance="family_default"
    )
    assert dutch.not_checked_title == "Niet te controleren"
    # Dutch numbers take a decimal comma.
    assert dutch.references[3] == Fact(
        "Eindoverbrenging", "3,15 (autobibliotheek, schatting voor de modelreeks)"
    )


def test_a_run_without_a_tire_size_or_live_speed_lists_every_source_as_couldnt_check() -> None:
    no_tire = _checks(
        [
            _check(source, "not_testable", "no_tire_reference")
            for source in ("wheel/tire", "driveline", "engine")
        ]
    )
    assert no_tire.checked == ()
    assert [line.value for line in no_tire.not_checked] == [
        "no tire size — add it to the car in Settings.",
        "no tire size — add it to the car in Settings.",
        "no tire size — connect an OBD-II adapter to measure RPM, or add the tire size to the car.",
    ]
    no_speed = _checks(
        [
            _check(source, "not_testable", "speed_missing")
            for source in ("wheel/tire", "driveline", "brakes")
        ]
    )
    assert no_speed.checked == ()
    assert no_speed.not_checked[0].value.startswith(
        "the live speed (GPS or OBD-II) was missing for most of the drive, so finding no "
        "match proves nothing"
    )


def test_a_fault_run_lists_the_matching_source_as_checked_and_the_top_gear_assumption() -> None:
    checks = _checks(
        [
            _check("wheel/tire", "candidate"),
            _check("driveline", "not_testable", "no_drive_reference"),
            _check("engine", "ruled_out_estimated", "top_gear_assumed"),
        ],
        rpm_source="estimated_top_gear",
    )
    assert checks.checked == (
        Fact("Wheels/tires", "a matching vibration was found"),
        Fact(
            "Engine",
            "checked in top gear only: engine RPM was estimated from speed assuming top gear, "
            "so lower gears were not checked — an OBD-II adapter measures RPM in every gear.",
        ),
    )
    assert checks.references[6] == Fact(
        "Engine RPM", "not measured; estimated from speed assuming top gear"
    )
    assert checks.not_checked == (
        Fact(
            "Driveline",
            "no final-drive ratio — add it to the car in Settings if you know it (optional).",
        ),
    )


def test_the_car_references_name_the_engine_and_its_firing_order() -> None:
    engine = {
        "fuel_type": "ICE",
        "engine_profile": {"layout": "inline", "cylinders": 6},
        "engine_orders": [
            {"code": "E1", "roles": ["rotating"]},
            {"code": "E3", "roles": ["firing"]},
        ],
    }
    ruled_out = [_check("engine", "ruled_out", "no_matching_order")]
    assert _checks(ruled_out, **engine).references[-2] == Fact("Engine", "Inline-6, fires at E3")
    assert _checks(ruled_out, lang="nl", **engine).references[-2] == Fact(
        "Motor", "6-in-lijn, ontsteking op E3"
    )


def test_an_ev_run_names_its_motor_calls_the_engine_not_applicable_and_skips_gearbox_rows() -> None:
    source_checks = [
        _check("wheel/tire", "ruled_out", "no_matching_order"),
        _check("driveline", "ruled_out", "no_matching_order"),
        _check("engine", "not_applicable", "electric_car"),
    ]
    ev = {"fuel_type": "EV", "final_drive_ratio": 9.05}
    checks = _checks(source_checks, **ev)
    assert checks.checked[1] == Fact(
        "Electric motor", "no vibration found at once or twice per motor revolution"
    )
    assert checks.not_checked == ()
    assert checks.not_applicable == (
        Fact("Combustion engine", "an electric car has no combustion engine"),
    )
    assert [line.label for line in checks.references] == [
        "Powertrain",
        "Tire size",
        "Reduction ratio (final drive)",
    ]
    assert "electrical and gear-mesh orders are not analyzed" in checks.references[0].value
    dutch = _checks(source_checks, lang="nl", **ev)
    assert dutch.checked[1].label == "Elektromotor"
    assert dutch.not_applicable[0].label == "Verbrandingsmotor"


def test_the_drive_layout_reference_names_what_turns_at_the_driveline_order() -> None:
    ruled_out = [_check("driveline", "ruled_out", "no_matching_order")]
    fwd = _checks(ruled_out, fuel_type="ICE", drive_layout="FWD", propshaft=False)
    assert fwd.checked == (Fact("Driveline", "no driveline-order vibration found"),)
    assert fwd.references[1] == Fact(
        "Drive layout", "front-wheel drive: the gearbox output shaft turns at the driveline order"
    )

    def layout(**conditions: Any) -> str:
        return _checks(ruled_out, fuel_type="ICE", **conditions).references[1].value

    assert (
        layout(drive_layout="AWD", propshaft=True)
        == "all-wheel drive: a propshaft to the rear axle and a drive to the front differential"
    )
    assert layout(drive_layout="RWD", propshaft=True) == (
        "rear-wheel drive: propshaft to the rear axle"
    )
    assert layout() == "not provided; driveline advice assumes a propshaft to the rear axle"


def test_a_road_order_on_the_engines_rhythm_without_measured_rpm_is_not_told_apart() -> None:
    checks = _checks(
        [
            _check("engine", "candidate"),
            _check("driveline", "not_testable", "same_rhythm_as_candidate"),
        ],
        fuel_type="ICE",
        drive_layout="RWD",
        propshaft=True,
    )
    assert checks.not_checked[0].value.startswith(
        "not told apart: without measured RPM, the engine's order turns at this rhythm in top gear"
    )


def test_a_plug_in_hybrids_engine_check_is_hedged_without_obd_and_untested_while_off() -> None:
    phev = _checks(
        [
            _check("wheel/tire", "ruled_out", "no_matching_order"),
            _check("engine", "ruled_out_estimated", "engine_may_be_off"),
        ],
        fuel_type="PHEV",
        rpm_source="estimated_top_gear",
    )
    assert "a plug-in hybrid's engine may have been off" in phev.checked[1].value
    assert "without OBD-II RPM the engine check is not conclusive" in phev.references[0].value
    off = _checks(
        [_check("engine", "not_testable", "engine_not_running")],
        fuel_type="PHEV",
        rpm_source="measured",
    )
    assert "the engine was off for most of the drive" in off.not_checked[0].value
    assert "checked only while OBD-II RPM showed it running" in off.references[0].value


def test_brake_checks_say_when_the_drive_did_not_brake_and_what_came_only_while_braking() -> None:
    no_braking = _checks(
        [
            _check("wheel/tire", "ruled_out", "no_matching_order"),
            _check("brakes", "not_testable", "no_braking"),
        ]
    )
    assert no_braking.not_checked == (
        Fact(
            "Brakes",
            "brake judder shows only while braking, and this drive did not brake firmly "
            "(coasting does not count) — do the guided test's firm stops, or brake firmly from "
            "about 100 km/h a few times during the drive.",
        ),
    )
    judder = _checks(
        [_check("wheel/tire", "ruled_out", "only_while_braking"), _check("brakes", "candidate")]
    )
    assert judder.checked[0] == Fact(
        "Wheels/tires",
        "the vibration at the wheel's rhythm came only while braking: the brakes, not a wheel "
        "or tire",
    )


def test_the_brake_tips_name_the_speed_to_brake_from_in_the_display_unit() -> None:
    wheels = _check("wheel/tire", "ruled_out", "no_matching_order")
    no_braking = _checks([wheels, _check("brakes", "not_testable", "no_braking")], speed_unit="mps")
    assert "brake firmly from about 28 m/s a few times" in no_braking.not_checked[0].value
    ev = _checks(
        [wheels, _check("brakes", "ruled_out_estimated", "regen_braking")],
        speed_unit="mps",
        fuel_type="EV",
    )
    assert "harder than regeneration alone, from about 28 m/s" in ev.checked[1].value


def test_an_ev_brake_tip_asks_for_firm_stops_on_the_pedal_in_dutch() -> None:
    ev = _checks(
        [
            _check("wheel/tire", "ruled_out", "no_matching_order"),
            _check("brakes", "ruled_out_estimated", "regen_braking"),
        ],
        lang="nl",
        speed_unit="mps",
        fuel_type="EV",
    )
    assert (
        "doe de stap stevig afremmen van de begeleide test met regeneratie op het laagste niveau"
        in ev.checked[1].value
    )
    assert "harder dan regeneratie alleen, vanaf ongeveer 28 m/s." in ev.checked[1].value


def test_a_no_fault_run_with_only_a_faint_residual_rules_it_out_as_faint() -> None:
    checks = _checks(
        [
            _check("wheel/tire", "ruled_out", "faint_only"),
            _check("driveline", "ruled_out", "no_matching_order"),
        ]
    )
    assert checks.checked[0] == Fact(
        "Wheels/tires", "found only faintly, at a level a healthy car also has: not a cause"
    )
