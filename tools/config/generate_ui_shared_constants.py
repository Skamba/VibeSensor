"""Generate frontend constants from shared backend-owned definitions."""

from __future__ import annotations

import json

from vibesensor.analysis.location_analysis import NEAR_TIE_DOMINANCE_THRESHOLD
from vibesensor.domain.analysis_settings import (
    ANALYSIS_SETTINGS_BOUNDS,
    ANALYSIS_SETTINGS_DEFAULTS,
)
from vibesensor.domain.capture_readiness import capture_capabilities
from vibesensor.domain.car import WEAK_FIELD_CONFIDENCES
from vibesensor.domain.locations import LOCATION_CODES
from vibesensor.dsp.constants import (
    FFT_N,
    PEAK_BANDWIDTH_HZ,
    PEAK_SEPARATION_HZ,
    SAMPLE_RATE_HZ,
    SPECTRUM_MAX_HZ,
    SPECTRUM_MIN_HZ,
)
from vibesensor.dsp.vibration_strength import (
    CALIBRATION_PROFILE_ID,
    PEAK_DETECTOR_VERSION,
    STRENGTH_ALGORITHM_VERSION,
)


def _render_export(name: str, value: object) -> str:
    return f"export const {name} = {json.dumps(value, indent=2)} as const;\n"


_WEAK_PROVENANCES = sorted(WEAK_FIELD_CONFIDENCES)
# One provenance of each grade the capture rule tells apart.
_PROVENANCE_OF = {
    "missing": "missing",
    "estimate": _WEAK_PROVENANCES[0],
    "checked": "official_exact",
}


def _render_car_capture_capabilities() -> str:
    """What a car's references let a run test, for every car the rule tells apart.

    The table of ``vibesensor.domain.capture_readiness.capture_capabilities`` for
    a car alone (no speed source, no OBD-II), keyed
    ``<fuel>|<tire>|<final drive>|<top gear>``; each row is wheel, driveline,
    engine. The car pages look a car up here instead of restating the rule.
    """
    lines = ["export const carCaptureCapabilities = {"]
    for fuel in ("ICE", "PHEV", "EV"):
        for tire in ("missing", "checked"):
            for final_drive in _PROVENANCE_OF:
                for top_gear in _PROVENANCE_OF:
                    capabilities = capture_capabilities(
                        tire=_PROVENANCE_OF[tire],
                        final_drive=_PROVENANCE_OF[final_drive],
                        top_gear=_PROVENANCE_OF[top_gear],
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
    exports = [
        _render_export("defaultLocationCodes", list(LOCATION_CODES)),
        _render_export("defaultAnalysisSettings", ANALYSIS_SETTINGS_DEFAULTS),
        # The range the server accepts for each setting; a request outside is refused.
        _render_export(
            "analysisSettingsBounds",
            {
                name: {"min": low, "max": high}
                for name, (low, high) in ANALYSIS_SETTINGS_BOUNDS.items()
            },
        ),
        _render_export(
            "defaultLiveAnalysisConfig",
            {
                "sampleRateHz": SAMPLE_RATE_HZ,
                "fftWindowSizeSamples": FFT_N,
                "spectrumMinHz": SPECTRUM_MIN_HZ,
                "spectrumMaxHz": SPECTRUM_MAX_HZ,
                "peakBandwidthHz": PEAK_BANDWIDTH_HZ,
                "peakSeparationHz": PEAK_SEPARATION_HZ,
                "strengthAlgorithmVersion": STRENGTH_ALGORITHM_VERSION,
                "peakDetectorVersion": PEAK_DETECTOR_VERSION,
                "calibrationProfileId": CALIBRATION_PROFILE_ID,
            },
        ),
        # Live calls one sensor the strongest only past the ratio the report's
        # location scoring calls a tie.
        _render_export("nearTieDominanceThreshold", NEAR_TIE_DOMINANCE_THRESHOLD),
        # Library confidences that make a car reference an estimate
        # (``domain.car.reference_is_estimate``).
        _render_export("weakReferenceProvenances", _WEAK_PROVENANCES),
        _render_car_capture_capabilities(),
    ]
    return (
        "// Generated from backend-owned shared constants\n"
        "// Do not edit manually; run make sync-contracts\n\n" + "\n".join(exports)
    )
