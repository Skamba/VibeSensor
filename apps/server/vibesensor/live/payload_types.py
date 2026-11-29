from __future__ import annotations

from typing import Literal, NotRequired, TypedDict

import numpy as np
import numpy.typing as npt

from vibesensor.dsp.order_bands import OrderBandPayload
from vibesensor.dsp.vibration_strength import StrengthPeak, VibrationStrengthMetrics
from vibesensor.ingest.sensor_payloads import SensorApiRow

# Bump this when the payload shape changes in a backwards-incompatible way.
SCHEMA_VERSION: str = "1"


class IntakeStatsPayload(TypedDict):
    total_ingested_samples: int
    total_compute_calls: int
    last_compute_duration_s: float
    last_compute_all_duration_s: float
    last_ingest_duration_s: float


class AxisMetrics(TypedDict):
    """One axis's amplitude spectrum (g) on its frequency bins (Hz)."""

    freq: npt.NDArray[np.float32]
    amp: npt.NDArray[np.float32]


class CombinedMetrics(TypedDict, total=False):
    peaks: list[StrengthPeak]
    strength_metrics: VibrationStrengthMetrics


class SensorMetrics(TypedDict, total=False):
    x: AxisMetrics
    y: AxisMetrics
    z: AxisMetrics
    combined: CombinedMetrics


class SpectrumSeriesPayload(TypedDict, total=False):
    combined_spectrum_amp_g: list[float]
    strength_metrics: VibrationStrengthMetrics
    peak_mg: float
    """The dominant peak's level in mg on the report's scale: the peak of a tone,
    the three axes as a vector (``docs/metrics.md``, "Diagnosis amplitude (mg)")."""
    freq: list[float]


class SpectraPayload(TypedDict, total=False):
    frame_fingerprint: str
    freq: list[float]
    sensors: dict[str, SpectrumSeriesPayload]


WsErrorCode = Literal["payload_build_failed"]


class WsErrorPayload(TypedDict):
    error: WsErrorCode


class WsSensorSelectionPayload(TypedDict, total=False):
    sensor_id: str | None


type RotationalSpeedMode = Literal["calculated", "measured"]
type RotationalSpeedReason = Literal[
    "missing_tire", "missing_final_drive", "missing_gear_ratio", "speed_unavailable"
]
"""Why a family has no speed: its first missing reference, else no speed reading."""


class RotationalSpeedValuePayload(TypedDict):
    rpm: float | None
    mode: RotationalSpeedMode | None
    reason: RotationalSpeedReason | None


class RotationalSpeedsPayload(TypedDict):
    basis_speed_source: str | None
    wheel: RotationalSpeedValuePayload
    driveshaft: RotationalSpeedValuePayload
    engine: RotationalSpeedValuePayload
    order_bands: list[OrderBandPayload] | None


class LiveWsPayload(TypedDict):
    schema_version: str
    server_time: str
    speed_mps: float | None
    sensors: list[SensorApiRow]
    selected_sensor_id: str | None
    rotational_speeds: RotationalSpeedsPayload | None
    spectra: NotRequired[SpectraPayload]
