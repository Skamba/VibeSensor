"""Core metadata, vehicle-profile, and frequency helpers for tests."""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Mapping
from functools import cache
from typing import Any

from vibesensor.common.units import KMH_TO_MPS
from vibesensor.domain.analysis_settings import ANALYSIS_SETTINGS_DEFAULTS
from vibesensor.domain.tire_spec import TireSpec
from vibesensor.settings.analysis_settings_schema import ANALYSIS_SETTINGS_NUMERIC_FIELDS

# Tests use the simulated car's specs (``simulator.profiles.SIMULATOR_CAR``) as
# their reference car, entered with the default analysis settings.
TEST_CAR_ASPECTS: dict[str, float] = {
    **ANALYSIS_SETTINGS_DEFAULTS,
    "tire_width_mm": 285.0,
    "tire_aspect_pct": 30.0,
    "rim_in": 21.0,
    "final_drive_ratio": 3.08,
    "current_gear_ratio": 0.64,
}
_TEST_TIRE = TireSpec.from_aspects(
    TEST_CAR_ASPECTS, deflection_factor=TEST_CAR_ASPECTS["tire_deflection_factor"]
)
assert _TEST_TIRE is not None
TIRE_CIRC = _TEST_TIRE.circumference_m
FINAL_DRIVE = TEST_CAR_ASPECTS["final_drive_ratio"]
GEAR_RATIO = TEST_CAR_ASPECTS["current_gear_ratio"]

# Canonical sensor names / corners
SENSOR_FL = "front-left"
SENSOR_FR = "front-right"
SENSOR_RL = "rear-left"
SENSOR_RR = "rear-right"
ALL_WHEEL_SENSORS = [SENSOR_FL, SENSOR_FR, SENSOR_RL, SENSOR_RR]

# ---------------------------------------------------------------------------
# Car profiles – five realistic vehicle configurations for cross-profile
# parameterised testing.  Each profile overrides tire geometry and drivetrain
# ratios that affect wheel/engine frequency calculations.
# ---------------------------------------------------------------------------


def _normalize_wheel_slot(name: str) -> str | None:
    normalized = name.strip().lower().replace("_", "-").replace(" ", "-")
    aliases = {
        "fl": SENSOR_FL,
        "fr": SENSOR_FR,
        "rl": SENSOR_RL,
        "rr": SENSOR_RR,
    }
    if normalized in aliases:
        return aliases[normalized]
    axle = "front" if "front" in normalized else "rear" if "rear" in normalized else None
    side = "left" if "left" in normalized else "right" if "right" in normalized else None
    if axle and side:
        return f"{axle}-{side}"
    return None


def _corner_transfer_fraction(fault_sensor: str, sink_sensor: str) -> float:
    """Deterministic transfer fraction for structure-borne coupling."""
    fault = _normalize_wheel_slot(fault_sensor)
    sink = _normalize_wheel_slot(sink_sensor)
    # Non-corner sensors still pick up cabin/chassis energy.
    if fault is None or sink is None:
        return 0.32
    if fault == sink:
        return 1.0
    fault_axle, fault_side = fault.split("-", maxsplit=1)
    sink_axle, sink_side = sink.split("-", maxsplit=1)
    if fault_side == sink_side and fault_axle != sink_axle:
        return 0.52
    if fault_axle == sink_axle and fault_side != sink_side:
        return 0.48
    return 0.40


def _fault_transfer_fraction(
    fault_sensor: str,
    sink_sensor: str,
    *,
    override: float | None,
) -> float:
    if sink_sensor == fault_sensor:
        return 1.0
    if override is not None:
        return max(0.0, min(1.0, override))
    # Keep realistic coupling while preserving clear localization headroom.
    return _corner_transfer_fraction(fault_sensor, sink_sensor) * 0.58


# ---------------------------------------------------------------------------
# Stable deterministic hash (replaces Python hash() which varies per process)
# ---------------------------------------------------------------------------


@cache
def _stable_hash(s: str) -> int:
    """Return a stable positive integer derived from *s* (deterministic across runs)."""
    return int(hashlib.md5(s.encode()).hexdigest(), 16)


# ---------------------------------------------------------------------------
# Metadata builder
# ---------------------------------------------------------------------------


def standard_metadata(*, language: str = "en", **overrides: Any) -> dict[str, Any]:
    """Return a minimal valid run-metadata dict."""
    meta: dict[str, Any] = {
        "tire_circumference_m": TIRE_CIRC,
        "raw_sample_rate_hz": 800.0,
        "final_drive_ratio": FINAL_DRIVE,
        "current_gear_ratio": GEAR_RATIO,
        "sensor_model": "ADXL345",
        "units": {"accel_x_g": "g"},
        "language": language,
    }
    meta.update(overrides)
    return canonicalize_run_context_metadata(meta)


def _tire_aspects_for_circumference(circumference_m: float) -> dict[str, float]:
    """Tire dimensions whose rolling circumference is *circumference_m*.

    The test car's own tires for ``TIRE_CIRC``; otherwise a 205/55 tire on the
    rim that gives the circumference at the default deflection.
    """
    if circumference_m == TIRE_CIRC:
        return {
            key: TEST_CAR_ASPECTS[key] for key in ("tire_width_mm", "tire_aspect_pct", "rim_in")
        }
    width_mm, aspect_pct = 205.0, 55.0
    diameter_mm = (
        circumference_m * 1000.0 / (math.pi * ANALYSIS_SETTINGS_DEFAULTS["tire_deflection_factor"])
    )
    return {
        "tire_width_mm": width_mm,
        "tire_aspect_pct": aspect_pct,
        "rim_in": (diameter_mm - 2.0 * width_mm * aspect_pct / 100.0) / 25.4,
    }


def canonicalize_run_context_metadata(metadata: dict[str, Any]) -> dict[str, Any]:
    """Project flat test metadata inputs into the canonical nested run-context shape."""
    normalized = dict(metadata)

    raw_settings = normalized.get("analysis_settings_snapshot")
    settings_snapshot = dict(raw_settings) if isinstance(raw_settings, Mapping) else {}
    for key in ANALYSIS_SETTINGS_NUMERIC_FIELDS:
        value = normalized.pop(key, None)
        if value is not None:
            settings_snapshot[key] = value
    tire_circumference_m = normalized.pop("tire_circumference_m", None)
    if tire_circumference_m is not None and "tire_width_mm" not in settings_snapshot:
        settings_snapshot.update(_tire_aspects_for_circumference(tire_circumference_m))
    if settings_snapshot:
        normalized["analysis_settings_snapshot"] = settings_snapshot

    raw_car = normalized.get("active_car_snapshot")
    active_car_snapshot = dict(raw_car) if isinstance(raw_car, Mapping) else {}
    for source_key, target_key in (
        ("active_car_id", "id"),
        ("car_name", "name"),
        ("car_type", "type"),
        ("car_variant", "variant"),
    ):
        value = normalized.pop(source_key, None)
        if value is not None:
            active_car_snapshot[target_key] = value
    if active_car_snapshot:
        normalized["active_car_snapshot"] = active_car_snapshot

    raw_symptom = normalized.pop("symptom", None)
    symptom = dict(raw_symptom) if isinstance(raw_symptom, Mapping) else {}
    if raw_symptom is not None and not isinstance(raw_symptom, Mapping):
        symptom["description"] = raw_symptom
    symptom_onset = normalized.pop("symptom_onset", None)
    if symptom_onset is not None:
        symptom["onset"] = symptom_onset
    symptom_context = normalized.pop("symptom_context", None)
    if symptom_context is not None:
        symptom["context"] = symptom_context
    if symptom:
        normalized["symptom"] = symptom

    return normalized


# ---------------------------------------------------------------------------
# Frequency helpers
# ---------------------------------------------------------------------------


def wheel_hz(speed_kmh: float) -> float:
    """Compute wheel-1x frequency for *speed_kmh*."""
    hz = speed_kmh * KMH_TO_MPS / TIRE_CIRC
    assert hz > 0
    return hz


def engine_hz(
    speed_kmh: float,
    gear_ratio: float = GEAR_RATIO,
    final_drive: float = FINAL_DRIVE,
) -> float:
    """Rough engine-1x Hz from speed (2-stroke assumption for simplicity)."""
    whz = wheel_hz(speed_kmh)
    return whz * final_drive * gear_ratio


# ---------------------------------------------------------------------------
# Diagnosis contract assertion helpers
# ---------------------------------------------------------------------------

_TOP_CAUSE_REQUIRED_FIELDS = (
    "finding_id",
    "suspected_source",
    "confidence",
    "strongest_location",
    "strongest_speed_band",
)


def _assert_confidence_valid(
    d: dict[str, Any],
    field: str,
    confidence_range: tuple[float, float],
) -> None:
    """Assert *field* in *d* is a finite number within *confidence_range*."""
    conf = d.get(field, 0.0)
    assert isinstance(conf, (int, float)), f"{field} is not numeric: {conf!r}"
    assert not math.isnan(conf), f"{field} is NaN"
    lo, hi = confidence_range
    assert lo <= conf <= hi, f"{field} {conf:.3f} not in [{lo:.2f}, {hi:.2f}]"


def _assert_source_contains(
    d: dict[str, Any],
    field: str,
    expected: str,
) -> None:
    """Assert *field* in *d* contains *expected* (case-insensitive)."""
    source = str(d.get(field, "")).lower()
    assert expected.lower() in source, f"Expected source containing {expected!r}, got {source!r}"


def _assert_location_contains(d: dict[str, Any], expected: str) -> None:
    """Assert ``strongest_location`` in *d* contains *expected* (case, ``-`` and ``_`` ignored)."""
    loc = str(d.get("strongest_location") or "").lower().replace("-", " ").replace("_", " ")
    assert expected.lower().replace("-", " ").replace("_", " ") in loc, (
        f"Expected location containing {expected!r}, got {loc!r}"
    )


def _assert_speed_band_overlap(band: str, min_kmh: float, max_kmh: float) -> None:
    """Assert a speed-band string overlaps the given range."""
    assert band and "km/h" in band, f"No valid speed band found: {band!r}"
    m = re.match(r"(\d+(?:\.\d+)?)\s*[-–]\s*(\d+(?:\.\d+)?)", band.replace("km/h", "").strip())
    assert m, f"Cannot parse speed band: {band!r}"
    low, high = float(m.group(1)), float(m.group(2))
    assert high > min_kmh and low < max_kmh, (
        f"Speed band {band} ({low}-{high}) does not overlap expected range {min_kmh}-{max_kmh} km/h"
    )


def assert_top_cause_contract(
    top_cause: dict[str, Any],
    *,
    required_fields: tuple[str, ...] = _TOP_CAUSE_REQUIRED_FIELDS,
    expected_source: str | None = None,
    expected_location: str | None = None,
    expected_speed_band_range: tuple[float, float] | None = None,
    confidence_range: tuple[float, float] = (0.0, 1.0),
    expect_no_weak_spatial: bool = False,
    expect_wheel_signatures: bool = False,
    expect_not_engine: bool = False,
) -> None:
    """Validate a top_cause dict satisfies the contract."""
    for field_name in required_fields:
        assert field_name in top_cause, (
            f"Missing required field '{field_name}' in top_cause: {list(top_cause.keys())}"
        )

    _assert_confidence_valid(top_cause, "confidence", confidence_range)

    if expected_source is not None:
        _assert_source_contains(top_cause, "suspected_source", expected_source)

    if expected_location is not None:
        _assert_location_contains(top_cause, expected_location)

    if expected_speed_band_range is not None:
        band = str(top_cause.get("strongest_speed_band") or "")
        _assert_speed_band_overlap(band, *expected_speed_band_range)

    if expect_no_weak_spatial:
        assert not top_cause.get("weak_spatial_separation", True), (
            "Expected strong spatial separation but got weak"
        )

    if expect_wheel_signatures:
        sigs = top_cause.get("signatures_observed", [])
        sig_text = " ".join(str(s).lower() for s in sigs)
        assert "wheel" in sig_text or "wiel" in sig_text, (
            f"Expected wheel/wiel signatures, got {sigs!r}"
        )

    if expect_not_engine:
        source = str(top_cause.get("source", "")).lower()
        assert "engine" not in source, f"Source should not be engine, got {source!r}"
        assert "driveline" not in source, f"Source should not be driveline, got {source!r}"


def assert_summary_sections(
    summary: dict[str, Any],
    *,
    expected_lang: str | None = None,
    required_sections: tuple[str, ...] = (
        "findings",
        "top_causes",
        "most_likely_origin",
        "phase_info",
        "run_suitability",
    ),
    min_findings: int = 0,
    min_top_causes: int = 0,
) -> None:
    """Validate the full summary dict has all required diagnosis sections."""
    for sec in required_sections:
        assert sec in summary, f"Missing required section '{sec}' in summary"

    if expected_lang is not None:
        assert summary.get("lang") == expected_lang, (
            f"Expected lang={expected_lang!r}, got {summary.get('lang')!r}"
        )

    findings = summary.get("findings", [])
    assert len(findings) >= min_findings, (
        f"Expected >= {min_findings} findings, got {len(findings)}"
    )

    top_causes = summary.get("top_causes", [])
    assert len(top_causes) >= min_top_causes, (
        f"Expected >= {min_top_causes} top_causes, got {len(top_causes)}"
    )
