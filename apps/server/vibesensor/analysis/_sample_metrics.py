"""Shared sample/strength metric helpers for diagnostics."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from vibesensor.analysis.constants import MEMS_NOISE_FLOOR_G
from vibesensor.dsp.vibration_strength import percentile, vibration_strength_db_scalar

if TYPE_CHECKING:
    from vibesensor.analysis.drive_table import DriveTable


def sensor_limit_g(sensor_model: object) -> float | None:
    if not isinstance(sensor_model, str):
        return None
    if "adxl345" in sensor_model.lower():
        return 16.0
    return None


def floor_from_peaks(peak_amps: Sequence[float]) -> float | None:
    """A sample's floor from its analysed peaks' amplitudes: the quiet end of three or more."""
    ordered = sorted(amp for amp in peak_amps if amp > 0)
    if len(ordered) < 3:
        return None
    floor = float(percentile(ordered, 0.20))
    return floor if floor > 0 else None


def run_noise_baseline_g_from_table(table: DriveTable) -> float | None:
    """Estimate run-level noise baseline as median of per-sample floor estimates."""
    floors = table.floor_amp_g[table.has_floor]
    if not floors.size:
        return None
    return float(percentile(sorted(floors.tolist()), 0.50))


def effective_baseline_floor(
    run_noise_baseline_g: float | None,
    *,
    extra_fallback: float | None = None,
) -> float:
    """Return a safe noise-floor value for SNR computations."""
    val = (
        run_noise_baseline_g
        if run_noise_baseline_g is not None
        else (extra_fallback if extra_fallback is not None else 0.0)
    )
    return float(max(float(MEMS_NOISE_FLOOR_G), float(val)))


def noise_baseline_db(run_noise_baseline_g: float | None) -> float | None:
    """The run's noise baseline in dB above the sensor's own noise floor, or None."""
    if run_noise_baseline_g is None:
        return None
    return vibration_strength_db_scalar(
        peak_band_rms_amp_g=effective_baseline_floor(run_noise_baseline_g),
        floor_amp_g=MEMS_NOISE_FLOOR_G,
    )
