"""Which axis of a sensor shows its strongest vibration."""

from __future__ import annotations

import math

from vibesensor.dsp.constants import PEAK_SEPARATION_HZ
from vibesensor.dsp.fft_analysis import AXES, BlockSpectrum
from vibesensor.dsp.vibration_strength import compute_vibration_strength_db

__all__ = ["dominant_axis"]

_AXIS_DOMINANCE_REL_TOL = 0.05


def dominant_axis(spectrum: BlockSpectrum, dominant_hz: float) -> str:
    """The axis with the highest peak near *dominant_hz*.

    ``""`` when no axis has a peak there, ``"combined"`` when the best two
    axes are within 5 % of each other.
    """
    matches: list[tuple[float, float, str]] = []
    for axis, amp_g in zip(AXES, spectrum.axis_amp_g, strict=True):
        peaks = compute_vibration_strength_db(
            freq_hz=spectrum.combined.freq_hz, combined_spectrum_amp_g_values=amp_g
        )["top_peaks"]
        near = [
            (-peak["amp"], abs(peak["hz"] - dominant_hz))
            for peak in peaks
            if abs(peak["hz"] - dominant_hz) <= PEAK_SEPARATION_HZ
        ]
        if near:
            matches.append((*min(near), axis))
    if not matches:
        return ""
    # The highest amplitude first, then the peak closest to the frequency.
    matches.sort()
    if len(matches) > 1 and math.isclose(
        matches[0][0], matches[1][0], rel_tol=_AXIS_DOMINANCE_REL_TOL, abs_tol=1e-9
    ):
        return "combined"
    return matches[0][2]
