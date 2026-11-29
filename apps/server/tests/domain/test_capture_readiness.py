from __future__ import annotations

from vibesensor.domain.capture_readiness import (
    CaptureCapabilities,
    CaptureReadinessCheck,
    CaptureReadinessPolicy,
    capture_capabilities,
)


def test_capture_readiness_check_properties_and_details_dict() -> None:
    check = CaptureReadinessCheck(
        check_key="speed_stable",
        state="fail",
        reason_key="speed_stabilizing",
        details=(("dwell_remaining_s", 2.5), ("speed_kmh", 82.0)),
    )

    assert check.failed
    assert not check.warning
    assert check.details_dict == {"dwell_remaining_s": 2.5, "speed_kmh": 82.0}


def test_capture_readiness_policy_defaults_cover_live_speed_sources() -> None:
    policy = CaptureReadinessPolicy()

    assert policy.min_ready_speed_kmh == 20.0
    assert policy.max_speed_age_s == 2.0
    assert policy.live_speed_sources == ("gps", "obd2")


def test_capture_capabilities_name_the_first_missing_reference() -> None:
    assert capture_capabilities(
        tire="missing", final_drive="missing", top_gear="missing", fuel_type=None
    ) == CaptureCapabilities(wheel="missing_tire", driveline="missing_tire", engine="missing_tire")
    assert capture_capabilities(
        tire="official_exact", final_drive="missing", top_gear="missing", fuel_type="ICE"
    ) == CaptureCapabilities(wheel="ok", driveline="missing_final_drive", engine="missing_ratios")
    assert (
        capture_capabilities(
            tire="official_exact", final_drive="user_confirmed", top_gear="missing", fuel_type=None
        ).engine
        == "missing_top_gear"
    )


def test_capture_capabilities_hedge_weak_ratios_and_hybrids() -> None:
    weak = capture_capabilities(
        tire="official_exact", final_drive="family_default", top_gear="unverified", fuel_type=None
    )
    assert weak == CaptureCapabilities(
        wheel="ok", driveline="estimated_final_drive", engine="estimated_ratios"
    )
    checked = {
        "tire": "official_exact",
        "final_drive": "user_confirmed",
        "top_gear": "official_derived",
    }
    assert capture_capabilities(**checked, fuel_type=None).engine == "estimated_top_gear"
    assert capture_capabilities(**checked, fuel_type="PHEV").engine == "hybrid_estimated"
    assert capture_capabilities(**checked, fuel_type="EV").engine == "not_applicable"


def test_capture_capabilities_measured_rpm_and_typed_in_speed() -> None:
    measured = capture_capabilities(
        tire="missing", final_drive="missing", top_gear="missing", fuel_type=None, rpm_measured=True
    )
    assert measured.engine == "measured"
    manual = capture_capabilities(
        tire="official_exact",
        final_drive="user_confirmed",
        top_gear="user_confirmed",
        fuel_type=None,
        manual_speed=True,
    )
    assert manual == CaptureCapabilities(
        wheel="manual_speed", driveline="manual_speed", engine="manual_speed"
    )
