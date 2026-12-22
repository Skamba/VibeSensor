"""Hand-built analysis rows for focused tests: one row per sensor and step, peaks placed by hand.

Only for edge cases the simulator benchmark cannot produce; diagnosis accuracy belongs
in ``tests/integration/test_diagnosis_accuracy_benchmark.py``.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from typing import Any

import numpy as np

from test_support.core import ALL_WHEEL_SENSORS, engine_hz, wheel_hz
from vibesensor.domain.locations import location_code_for_label
from vibesensor.dsp.fft_analysis import BlockSpectrum
from vibesensor.dsp.strength_bands import bucket_for_strength
from vibesensor.dsp.window_spectrum import WindowSpectrum
from vibesensor.live.models import AnalysisTimeRange, ComputedMetrics, MetricsSnapshot

# The live spectrum's bins: 2048-point FFT at 800 Hz, 5 to 200 Hz.
_AXIS_SPECTRUM_FREQ_HZ = np.fft.rfftfreq(2048, d=1.0 / 800.0)[13:513].astype(np.float32)


def sensor_mac_id(sensor_name: str) -> str:
    """A stable MAC-style sensor id (12 hex digits) for a synthetic sensor name.

    Real sensors are keyed by MAC, never by their name or mounting location, so
    synthetic samples keep the three distinct and joins on any of them are exercised.
    """
    return "02" + hashlib.sha1(sensor_name.encode("utf-8")).hexdigest()[:10]


def live_metrics(
    *axis_tones: tuple[float, float] | None,
    strength_db: float = 22.0,
    peak_amp_g: float = 0.12,
    floor_amp_g: float = 0.003,
    top_peaks: Sequence[tuple[float, float]] = ((15.0, 0.12),),
    time_range: AnalysisTimeRange | None = None,
    with_spectrum: bool = True,
) -> ComputedMetrics:
    """What the live processor computed for a sensor.

    *top_peaks* are its combined spectrum's ``(hz, amp_g)`` peaks. Each of
    *axis_tones* is one axis's ``(hz, amp_g)`` tone, on a faint flat floor.
    """
    if time_range is None:
        time_range = AnalysisTimeRange(start_s=0.0, end_s=1.0, synced=False, centre_s=0.5)
    axis_amp_g = np.full((3, _AXIS_SPECTRUM_FREQ_HZ.size), 1e-4, dtype=np.float32)
    for axis, tone in enumerate(axis_tones):
        if tone is not None:
            axis_amp_g[axis, int(np.argmin(np.abs(_AXIS_SPECTRUM_FREQ_HZ - tone[0])))] = tone[1]
    spectrum = BlockSpectrum(
        combined=WindowSpectrum(freq_hz=_AXIS_SPECTRUM_FREQ_HZ, amp_g=axis_amp_g[0]),
        axis_amp_g=axis_amp_g,
        strength={
            "vibration_strength_db": strength_db,
            "strength_bucket": bucket_for_strength(strength_db),
            "peak_amp_g": peak_amp_g,
            "noise_floor_amp_g": floor_amp_g,
            "top_peaks": [
                {
                    "hz": hz,
                    "amp": amp_g,
                    "vibration_strength_db": strength_db,
                    "strength_bucket": bucket_for_strength(strength_db),
                }
                for hz, amp_g in top_peaks
            ],
        },
    )
    return ComputedMetrics(
        snapshot=MetricsSnapshot(
            sensor_id="",
            sample_rate_hz=800,
            fft_block=None,
            time_range=time_range,
            ingest_generation=1,
            buffer_epoch=0,
            reset_generation=0,
        ),
        spectrum=spectrum if with_spectrum else None,
        time_range=time_range,
        duration_s=0.0,
    )


def make_sample(
    *,
    t_s: float,
    speed_kmh: float,
    sensor_name: str,
    top_peaks: list[dict[str, float]] | None = None,
    vibration_strength_db: float = 15.0,
    strength_floor_amp_g: float = 0.003,
    accel_x_g: float = 0.02,
    accel_y_g: float = 0.02,
    accel_z_g: float = 0.10,
    engine_rpm: float | None = None,
    dominant_freq_hz: float | None = None,
    location: str = "",
    sensor_id: str | None = None,
    strength_peak_amp_g: float | None = None,
) -> dict[str, Any]:
    """Build a single JSONL-style sensor sample dict."""
    sample: dict[str, Any] = {
        "t_s": t_s,
        "speed_kmh": speed_kmh,
        "accel_x_g": accel_x_g,
        "accel_y_g": accel_y_g,
        "accel_z_g": accel_z_g,
        "vibration_strength_db": vibration_strength_db,
        "strength_bucket": bucket_for_strength(vibration_strength_db),
        "strength_floor_amp_g": strength_floor_amp_g,
        "sensor_name": sensor_name,
        "sensor_id": sensor_id or sensor_mac_id(sensor_name),
        "top_peaks": top_peaks or [],
        "frames_dropped_total": 0,
        "queue_overflow_drops": 0,
    }
    if engine_rpm is not None:
        sample["engine_rpm"] = engine_rpm
    if dominant_freq_hz is not None:
        sample["dominant_freq_hz"] = dominant_freq_hz
    # Placing a sensor names it after its location, so a sensor named like a
    # location is a placed one; only the location code places it.
    if location := location or location_code_for_label(sensor_name) or "":
        sample["location"] = location
    if strength_peak_amp_g is not None:
        sample["strength_peak_amp_g"] = strength_peak_amp_g
    return sample


def _stable_hash(s: str) -> int:
    """An integer from *s*, the same in every process (``hash`` is not)."""
    return int(hashlib.md5(s.encode()).hexdigest(), 16)


def make_noise_samples(
    *,
    sensors: list[str],
    speed_kmh: float = 60.0,
    n_samples: int = 30,
    start_t_s: float = 0.0,
) -> list[dict[str, Any]]:
    """Generate broadband road-noise baseline on all *sensors*."""
    noise_amp = 0.004
    samples: list[dict[str, Any]] = []
    for i in range(n_samples):
        t = start_t_s + i
        for sensor in sensors:
            offset = _stable_hash(sensor) % 20
            peaks = [
                {"hz": 15.0 + offset, "amp": noise_amp},
                {"hz": 34.0, "amp": noise_amp * 0.7},
                {"hz": 88.0, "amp": noise_amp * 0.5},
            ]
            samples.append(
                make_sample(
                    t_s=t,
                    speed_kmh=speed_kmh,
                    sensor_name=sensor,
                    top_peaks=peaks,
                    vibration_strength_db=10.0,
                    strength_floor_amp_g=noise_amp,
                ),
            )
    return samples


def _transfer_fraction(fault_sensor: str, sensor: str) -> float:
    """How much of a fault at one sensor another feels through the car's structure."""
    if fault_sensor not in ALL_WHEEL_SENSORS or sensor not in ALL_WHEEL_SENSORS:
        coupling = 0.32
    else:
        fault_axle, fault_side = fault_sensor.split("-")
        axle, side = sensor.split("-")
        coupling = 0.52 if side == fault_side else 0.48 if axle == fault_axle else 0.40
    return coupling * 0.58


def make_fault_samples(
    *,
    fault_sensor: str,
    sensors: list[str],
    speed_kmh: float = 80.0,
    n_samples: int = 30,
    start_t_s: float = 0.0,
    fault_amp: float = 0.06,
    second_fault: tuple[str, float] | None = None,
) -> list[dict[str, Any]]:
    """A wheel imbalance (T1 and T2) at *fault_sensor*, felt fainter at the other *sensors*.

    *second_fault* is another wheel's sensor and its T1 amplitude (g).
    """
    noise_amp = 0.004
    whz = wheel_hz(speed_kmh)
    faults = {fault_sensor: fault_amp, **dict([second_fault] if second_fault else [])}
    rows: list[tuple[str, list[dict[str, float]], float]] = []
    for sensor in sensors:
        peaks: list[dict[str, float]] = []
        if sensor in faults:
            first = sensor == fault_sensor
            amp = faults[sensor]
            peaks += [
                {"hz": whz, "amp": amp},
                {"hz": whz * 2, "amp": amp * (0.4 if first else 0.35)},
                {"hz": 142.5 if first else 87.3, "amp": noise_amp},
            ]
        for source, amp in faults.items():
            if source == sensor:
                continue
            transfer = _transfer_fraction(source, sensor)
            peaks.append({"hz": whz, "amp": amp * transfer})
            if second_fault is None:
                peaks.append({"hz": whz * 2, "amp": amp * transfer * 0.24})
        if sensor not in faults:
            peaks += [{"hz": 142.5, "amp": noise_amp}, {"hz": 87.3, "amp": noise_amp * 0.8}]
        strength_db = 8.0 if sensor not in faults else 26.0 if sensor == fault_sensor else 24.0
        rows.append((sensor, peaks, strength_db))
    return [
        make_sample(
            t_s=start_t_s + i,
            speed_kmh=speed_kmh,
            sensor_name=sensor,
            top_peaks=[dict(peak) for peak in peaks],
            vibration_strength_db=strength_db,
            strength_floor_amp_g=noise_amp,
        )
        for i in range(n_samples)
        for sensor, peaks, strength_db in rows
    ]


def make_engine_order_samples(
    *,
    sensors: list[str],
    speed_kmh: float = 80.0,
    n_samples: int = 30,
    start_t_s: float = 0.0,
    engine_amp: float = 0.05,
    engine_order_hz: float | None = None,
) -> list[dict[str, Any]]:
    """Generate engine-order harmonics on all sensors."""
    ehz = engine_order_hz if engine_order_hz is not None else engine_hz(speed_kmh)
    samples: list[dict[str, Any]] = []
    for i in range(n_samples):
        t = start_t_s + i
        for sensor in sensors:
            jitter = (_stable_hash(sensor + str(i)) % 10) * 0.001
            peaks = [
                {"hz": ehz, "amp": engine_amp + jitter},
                {"hz": ehz * 2, "amp": (engine_amp + jitter) * 0.5},
                {"hz": ehz * 0.5, "amp": (engine_amp + jitter) * 0.3},
                {"hz": 200.0, "amp": 0.004},
            ]
            samples.append(
                make_sample(
                    t_s=t,
                    speed_kmh=speed_kmh,
                    sensor_name=sensor,
                    top_peaks=peaks,
                    vibration_strength_db=24.0,
                    strength_floor_amp_g=0.004,
                    engine_rpm=ehz * 60.0,
                ),
            )
    return samples
