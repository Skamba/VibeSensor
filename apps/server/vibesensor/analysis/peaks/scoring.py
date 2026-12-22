"""Score a frequency bin's peaks and state them as a finding."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from math import log1p, sqrt

import numpy as np

from vibesensor.analysis.constants import (
    MEMS_NOISE_FLOOR_G,
    NEGLIGIBLE_STRENGTH_MAX_DB,
    SNR_LOG_DIVISOR,
)
from vibesensor.analysis.drive_table import DriveTable
from vibesensor.analysis.math_utils import ramp
from vibesensor.analysis.peaks.accumulation import PeakBin
from vibesensor.analysis.peaks.classification import classify_peak_type
from vibesensor.domain.driving_segment import DrivingPhase
from vibesensor.domain.finding import Finding
from vibesensor.domain.finding_evidence import FindingEvidence
from vibesensor.domain.finding_types import FindingKind, VibrationSource
from vibesensor.dsp.vibration_strength import percentile, vibration_strength_db_scalar

_LOCATION_RESCUE_MIN_SAMPLES = 3
_BASELINE_NOISE_CONFIDENCE_MIN = 0.02
_BASELINE_NOISE_CONFIDENCE_MAX = 0.12
_BASELINE_NOISE_CONFIDENCE_BASE = 0.02
_BASELINE_NOISE_PRESENCE_WEIGHT = 0.05
_TRANSIENT_CONFIDENCE_MIN = 0.05
_TRANSIENT_CONFIDENCE_MAX = 0.22
_TRANSIENT_CONFIDENCE_BASE = 0.05
_TRANSIENT_PRESENCE_WEIGHT = 0.10
_TRANSIENT_SNR_WEIGHT = 0.07
_CONFIDENCE_MIN = 0.10
_CONFIDENCE_MAX = 0.75
_CONFIDENCE_BASE = 0.10
_PRESENCE_WEIGHT = 0.35
_SNR_WEIGHT = 0.15
_BURSTINESS_WEIGHT = 0.15
_SPATIAL_PENALTY_BASE = 0.35
_SPATIAL_PENALTY_RANGE = 0.65
_LOW_SPATIAL_CONCENTRATION_THRESHOLD = 0.35
_LOW_SPATIAL_CONCENTRATION_CAP = 0.35
# The caps lift over a ramp past their edge, as the order caps do
# (docs/metrics.md, "Confidence levels"): spatial concentration 0.35-0.45,
# strength 8-12 dB.
_LOW_SPATIAL_CONCENTRATION_RAMP = 0.10
_NEGLIGIBLE_STRENGTH_CAP = 0.40
_NEGLIGIBLE_STRENGTH_RAMP_DB = 4.0

_SOURCE_OF_PEAK_TYPE = {
    "baseline_noise": VibrationSource.BASELINE_NOISE,
    "transient": VibrationSource.TRANSIENT_IMPACT,
}


@dataclass(frozen=True, slots=True)
class DriveTotals:
    """What a bin's peaks are weighed against: how much of the drive there was to hear them in."""

    n_samples: int
    # Samples per sensor location and per speed bin.
    samples_by_location: Mapping[str, int]
    samples_by_speed_bin: Mapping[str, int]
    noise_baseline_g: float | None

    @classmethod
    def of(cls, table: DriveTable, noise_baseline_g: float | None) -> DriveTotals:
        counts = np.bincount(table.location_of, minlength=len(table.locations)).tolist()
        return cls(
            n_samples=table.size,
            samples_by_location={
                location: count
                for location, count, located in zip(
                    table.locations, counts, table.located.tolist(), strict=True
                )
                if located and count
            },
            samples_by_speed_bin=table.speed_bin_counts(),
            noise_baseline_g=noise_baseline_g,
        )


def peak_finding(peaks: PeakBin, drive: DriveTotals) -> Finding:
    """The finding of one frequency bin's peaks, all but the speed band they are strongest in."""
    amps = sorted(peaks.amps)
    median_amp = _percentile(amps, 0.50)
    p95_amp = _percentile(amps, 0.95)
    burstiness = amps[-1] / median_amp if median_amp > 1e-9 else 0.0
    noise_floor_g = drive.noise_baseline_g
    if noise_floor_g is None:
        noise_floor_g = sum(sorted(peaks.floors)) / len(peaks.floors)
    noise_floor_g = max(MEMS_NOISE_FLOOR_G, noise_floor_g)
    snr = p95_amp / noise_floor_g
    strength_db = vibration_strength_db_scalar(
        peak_band_rms_amp_g=p95_amp, floor_amp_g=noise_floor_g
    )

    presence_ratio = _presence_ratio(peaks, drive)
    spatial_uniformity = (
        len(peaks.location_counts) / len(drive.samples_by_location)
        if len(drive.samples_by_location) >= 2
        else None
    )
    speed_uniformity = _speed_uniformity(peaks, drive)
    spatial_concentration = (
        max(peaks.location_counts.values()) / len(amps) if peaks.location_counts else 1.0
    )
    peak_type = classify_peak_type(
        presence_ratio,
        burstiness,
        snr=snr,
        spatial_uniformity=spatial_uniformity,
        speed_uniformity=speed_uniformity,
    )
    transient = peak_type == "transient"
    phase_hits = sum(peaks.phase_counts.values())
    cruise_hits = peaks.phase_counts.get(DrivingPhase.CRUISE.value, 0)
    return Finding(
        finding_id="F_PEAK",
        finding_key=f"peak_{peaks.center_hz:.0f}hz",
        suspected_source=_SOURCE_OF_PEAK_TYPE.get(peak_type, VibrationSource.UNKNOWN_RESONANCE),
        confidence=_compute_peak_confidence(
            peak_type=peak_type,
            presence_ratio=presence_ratio,
            raw_snr=snr,
            burstiness=burstiness,
            spatial_concentration=spatial_concentration,
            has_location_counts=bool(peaks.location_counts),
            peak_strength_db=strength_db,
        ),
        order=f"{peaks.center_hz:.1f} Hz",
        severity="info" if transient else "diagnostic",
        peak_classification=peak_type,
        kind=FindingKind.INFORMATIONAL if transient else FindingKind.DIAGNOSTIC,
        ranking_score=presence_ratio**2 * p95_amp,
        vibration_strength_db=strength_db,
        cruise_fraction=cruise_hits / phase_hits if phase_hits else 0.0,
        evidence=FindingEvidence(
            match_rate=presence_ratio,
            possible_samples=drive.n_samples,
            matched_samples=len(amps),
            presence_ratio=presence_ratio,
            burstiness=burstiness,
            spatial_concentration=spatial_concentration,
            spatial_uniformity=spatial_uniformity or 0.0,
            speed_uniformity=speed_uniformity or 0.0,
            vibration_strength_db=strength_db,
        ),
    )


def _percentile(ordered: list[float], q: float) -> float:
    return float(percentile(ordered, q)) if len(ordered) >= 2 else ordered[-1]


def _presence_ratio(peaks: PeakBin, drive: DriveTotals) -> float:
    """The share of the drive's windows with a peak here, or a well-sampled sensor's if higher."""
    presence = len(peaks.amps) / max(1, drive.n_samples)
    for location, total in drive.samples_by_location.items():
        if total >= _LOCATION_RESCUE_MIN_SAMPLES:
            presence = max(presence, peaks.location_counts.get(location, 0) / total)
    return presence


def _speed_uniformity(peaks: PeakBin, drive: DriveTotals) -> float | None:
    """The standard deviation of the hit rate over the drive's speed bins; None for one bin."""
    if len(drive.samples_by_speed_bin) < 2:
        return None
    rate_sum = square_sum = 0.0
    populated = 0
    for speed_bin, total in drive.samples_by_speed_bin.items():
        if total:
            rate = peaks.speed_bin_counts.get(speed_bin, 0) / total
            rate_sum += rate
            square_sum += rate * rate
            populated += 1
    if not populated:
        return None
    mean = rate_sum / populated
    return sqrt(max(0.0, square_sum / populated - mean * mean))


def _compute_peak_confidence(
    *,
    peak_type: str,
    presence_ratio: float,
    raw_snr: float,
    burstiness: float,
    spatial_concentration: float,
    has_location_counts: bool,
    peak_strength_db: float,
) -> float:
    """Apply the shared confidence policy for classified peak bins."""
    snr_score = min(1.0, log1p(raw_snr) / SNR_LOG_DIVISOR)
    spatial_penalty = (
        (_SPATIAL_PENALTY_BASE + _SPATIAL_PENALTY_RANGE * spatial_concentration)
        if has_location_counts
        else 1.0
    )

    if peak_type == "baseline_noise":
        return max(
            _BASELINE_NOISE_CONFIDENCE_MIN,
            min(
                _BASELINE_NOISE_CONFIDENCE_MAX,
                _BASELINE_NOISE_CONFIDENCE_BASE + _BASELINE_NOISE_PRESENCE_WEIGHT * presence_ratio,
            ),
        )
    if peak_type == "transient":
        return max(
            _TRANSIENT_CONFIDENCE_MIN,
            min(
                _TRANSIENT_CONFIDENCE_MAX,
                _TRANSIENT_CONFIDENCE_BASE
                + _TRANSIENT_PRESENCE_WEIGHT * presence_ratio
                + _TRANSIENT_SNR_WEIGHT * snr_score,
            ),
        )

    base_confidence = max(
        _CONFIDENCE_MIN,
        min(
            _CONFIDENCE_MAX,
            _CONFIDENCE_BASE
            + _PRESENCE_WEIGHT * presence_ratio
            + _SNR_WEIGHT * snr_score
            + _BURSTINESS_WEIGHT * min(1.0, 1.0 - burstiness / 10.0),
        ),
    )
    confidence = base_confidence * spatial_penalty
    # Each cap lifts over a short ramp past its edge rather than vanishing there.
    if has_location_counts:
        low = _LOW_SPATIAL_CONCENTRATION_THRESHOLD
        confidence = min(
            confidence,
            _lifting_cap(
                _LOW_SPATIAL_CONCENTRATION_CAP,
                ramp(spatial_concentration, low, low + _LOW_SPATIAL_CONCENTRATION_RAMP),
            ),
        )
    lifted = ramp(
        peak_strength_db,
        NEGLIGIBLE_STRENGTH_MAX_DB,
        NEGLIGIBLE_STRENGTH_MAX_DB + _NEGLIGIBLE_STRENGTH_RAMP_DB,
    )
    return min(confidence, _lifting_cap(_NEGLIGIBLE_STRENGTH_CAP, lifted))


def _lifting_cap(cap: float, lifted: float) -> float:
    """*cap* at *lifted* 0, rising to the peak confidence maximum at 1."""
    return cap + lifted * (_CONFIDENCE_MAX - cap)
