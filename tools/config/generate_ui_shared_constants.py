"""Generate frontend constants from shared backend-owned definitions."""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path
from typing import TypeGuard

ROOT = Path(__file__).resolve().parents[2]
DOMAIN_ROOT = ROOT / "apps" / "server" / "vibesensor" / "domain"
SERVER_ROOT = ROOT / "apps" / "server" / "vibesensor"
LOCATIONS_PATH = DOMAIN_ROOT / "locations.py"
ANALYSIS_SETTINGS_PATH = DOMAIN_ROOT / "analysis_settings.py"
DSP_CONSTANTS_PATH = SERVER_ROOT / "dsp" / "constants.py"
VIBRATION_STRENGTH_PATH = SERVER_ROOT / "dsp" / "vibration_strength.py"
LOCATION_ANALYSIS_PATH = SERVER_ROOT / "analysis" / "location_analysis.py"


def _is_string_dict(value: object) -> TypeGuard[dict[str, str]]:
    return isinstance(value, dict) and all(
        isinstance(key, str) and isinstance(item, str) for key, item in value.items()
    )


def _is_numeric_dict(value: object) -> TypeGuard[dict[str, int | float]]:
    return isinstance(value, dict) and all(
        isinstance(key, str)
        and isinstance(item, (int, float))
        and not isinstance(item, bool)
        for key, item in value.items()
    )


def _load_literal_constant(module_path: Path, constant_name: str) -> object:
    tree = ast.parse(module_path.read_text(encoding="utf-8"), filename=str(module_path))
    for node in tree.body:
        value_node: ast.expr | None = None
        if isinstance(node, ast.AnnAssign):
            target = node.target
            if (
                isinstance(target, ast.Name)
                and target.id == constant_name
                and node.value is not None
            ):
                value_node = node.value
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == constant_name:
                    value_node = node.value
                    break
        if value_node is None:
            continue
        return ast.literal_eval(value_node)
    msg = f"Could not find {constant_name} in {module_path}"
    raise ValueError(msg)


def _load_string_dict_constant(module_path: Path, constant_name: str) -> dict[str, str]:
    value = _load_literal_constant(module_path, constant_name)
    if not _is_string_dict(value):
        msg = f"{module_path}::{constant_name} must be a dict[str, str] literal"
        raise ValueError(msg)
    return dict(value)


def _load_numeric_dict_constant(
    module_path: Path, constant_name: str
) -> dict[str, int | float]:
    value = _load_literal_constant(module_path, constant_name)
    if not _is_numeric_dict(value):
        msg = f"{module_path}::{constant_name} must be a dict[str, number] literal"
        raise ValueError(msg)
    return dict(value)


def _load_bounds_dict_constant(
    module_path: Path, constant_name: str
) -> dict[str, dict[str, int | float]]:
    value = _load_literal_constant(module_path, constant_name)
    if not isinstance(value, dict) or not all(
        isinstance(key, str)
        and isinstance(bounds, tuple)
        and len(bounds) == 2
        and all(
            isinstance(item, (int, float)) and not isinstance(item, bool)
            for item in bounds
        )
        for key, bounds in value.items()
    ):
        msg = f"{module_path}::{constant_name} must be a dict[str, (min, max)] literal"
        raise ValueError(msg)
    return {key: {"min": bounds[0], "max": bounds[1]} for key, bounds in value.items()}


def _load_number_constant(module_path: Path, constant_name: str) -> int | float:
    value = _load_literal_constant(module_path, constant_name)
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        msg = f"{module_path}::{constant_name} must be a numeric literal"
        raise ValueError(msg)
    return value


def _load_string_constant(module_path: Path, constant_name: str) -> str:
    value = _load_literal_constant(module_path, constant_name)
    if not isinstance(value, str):
        msg = f"{module_path}::{constant_name} must be a string literal"
        raise ValueError(msg)
    return value


def _render_export(name: str, value: object) -> str:
    return f"export const {name} = {json.dumps(value, indent=2)} as const;\n"


_REFERENCE_GRADES = ("missing", "estimate", "checked")


def _reference_provenances() -> tuple[tuple[str, ...], dict[str, str]]:
    """The weak provenances, and one provenance of each grade the rule tells apart."""
    from vibesensor.domain.car import WEAK_FIELD_CONFIDENCES

    weak = tuple(sorted(WEAK_FIELD_CONFIDENCES))
    return weak, {
        "missing": "missing",
        "estimate": weak[0],
        "checked": "official_exact",
    }


def _render_car_capture_capabilities() -> str:
    """What a car's references let a run test, for every car the rule tells apart.

    The table of ``vibesensor.domain.capture_readiness.capture_capabilities`` for
    a car alone (no speed source, no OBD-II), keyed
    ``<fuel>|<tire>|<final drive>|<top gear>``; each row is wheel, driveline,
    engine. The car pages look a car up here instead of restating the rule.
    """
    from vibesensor.domain.capture_readiness import capture_capabilities

    _weak, provenance_of = _reference_provenances()
    lines = ["export const carCaptureCapabilities = {"]
    for fuel in ("ICE", "PHEV", "EV"):
        for tire in ("missing", "checked"):
            for final_drive in _REFERENCE_GRADES:
                for top_gear in _REFERENCE_GRADES:
                    capabilities = capture_capabilities(
                        tire=provenance_of[tire],
                        final_drive=provenance_of[final_drive],
                        top_gear=provenance_of[top_gear],
                        fuel_type=fuel,
                    )
                    row = [
                        capabilities.wheel,
                        capabilities.driveline,
                        capabilities.engine,
                    ]
                    key = f"{fuel}|{tire}|{final_drive}|{top_gear}"
                    lines.append(f"  {json.dumps(key)}: {json.dumps(row)},")
    lines.append("} as const;\n")
    return "\n".join(lines)


def render_ui_shared_constants_module() -> str:
    location_codes = _load_string_dict_constant(LOCATIONS_PATH, "LOCATION_CODES")
    analysis_settings = _load_numeric_dict_constant(
        ANALYSIS_SETTINGS_PATH, "ANALYSIS_SETTINGS_DEFAULTS"
    )
    live_analysis_config = {
        "sampleRateHz": _load_number_constant(DSP_CONSTANTS_PATH, "SAMPLE_RATE_HZ"),
        "fftWindowSizeSamples": _load_number_constant(DSP_CONSTANTS_PATH, "FFT_N"),
        "spectrumMinHz": _load_number_constant(DSP_CONSTANTS_PATH, "SPECTRUM_MIN_HZ"),
        "spectrumMaxHz": _load_number_constant(DSP_CONSTANTS_PATH, "SPECTRUM_MAX_HZ"),
        "peakBandwidthHz": _load_number_constant(
            VIBRATION_STRENGTH_PATH, "PEAK_BANDWIDTH_HZ"
        ),
        "peakSeparationHz": _load_number_constant(
            VIBRATION_STRENGTH_PATH, "PEAK_SEPARATION_HZ"
        ),
        "strengthAlgorithmVersion": _load_string_constant(
            VIBRATION_STRENGTH_PATH, "STRENGTH_ALGORITHM_VERSION"
        ),
        "peakDetectorVersion": _load_string_constant(
            VIBRATION_STRENGTH_PATH, "PEAK_DETECTOR_VERSION"
        ),
        "calibrationProfileId": _load_string_constant(
            VIBRATION_STRENGTH_PATH, "CALIBRATION_PROFILE_ID"
        ),
    }
    return (
        "// Generated from backend-owned shared constants\n"
        "// Do not edit manually; run make sync-contracts\n\n"
        + _render_export("defaultLocationCodes", list(location_codes.keys()))
        + "\n"
        + _render_export("defaultAnalysisSettings", analysis_settings)
        + "\n"
        # The range the server accepts for each setting; a request outside is refused.
        + _render_export(
            "analysisSettingsBounds",
            _load_bounds_dict_constant(
                ANALYSIS_SETTINGS_PATH, "ANALYSIS_SETTINGS_BOUNDS"
            ),
        )
        + "\n"
        + _render_export("defaultLiveAnalysisConfig", live_analysis_config)
        + "\n"
        # Live calls one sensor the strongest only past the ratio the report's
        # location scoring calls a tie.
        + _render_export(
            "nearTieDominanceThreshold",
            _load_number_constant(
                LOCATION_ANALYSIS_PATH, "NEAR_TIE_DOMINANCE_THRESHOLD"
            ),
        )
        + "\n"
        # Library confidences that make a car reference an estimate
        # (``domain.car.reference_is_estimate``).
        + _render_export("weakReferenceProvenances", list(_reference_provenances()[0]))
        + "\n"
        + _render_car_capture_capabilities()
    )


def main() -> None:
    sys.stdout.write(render_ui_shared_constants_module())


if __name__ == "__main__":
    main()
