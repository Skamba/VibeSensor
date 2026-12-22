"""The WebSocket ``spectra`` payload, built from the sensors' buffers.

:class:`~vibesensor.live.processor.SignalProcessor` calls this while holding
its buffer lock.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from vibesensor.common.units import G_TO_MG
from vibesensor.dsp.window_spectrum import tone_line_level_g
from vibesensor.live.payload_types import SpectraPayload, SpectrumSeriesPayload

if TYPE_CHECKING:
    from vibesensor.dsp.fft_analysis import BlockSpectrum, FloatArray
    from vibesensor.live.buffers import SensorBuffer

__all__ = ["build_multi_spectrum_payload"]


def _sensor_payload(spectrum: BlockSpectrum) -> SpectrumSeriesPayload:
    combined = spectrum.combined
    peak_mg = 0.0
    if combined.bin_hz > 0:
        # The level as the report reads it: a steady tone's peak, the axes as a vector.
        peak_mg = (
            spectrum.strength["peak_amp_g"] / tone_line_level_g(1.0, combined.bin_hz) * G_TO_MG
        )
    return {
        "combined_spectrum_amp_g": combined.amp_g.tolist(),
        "strength_metrics": spectrum.strength,
        "peak_mg": peak_mg,
    }


def _same_bins(left: FloatArray, right: FloatArray) -> bool:
    return left is right or (
        left.size == right.size and np.allclose(left, right, rtol=0.0, atol=1e-6)
    )


def build_multi_spectrum_payload(
    buffers: dict[str, SensorBuffer], sensor_ids: list[str]
) -> SpectraPayload:
    """The latest spectra of those of *sensor_ids* that have one.

    The frequencies are sent once, at the top level, when all the sensors
    share them, and with each sensor when they do not.
    """
    sensors: dict[str, SpectrumSeriesPayload] = {}
    freqs: dict[str, FloatArray] = {}
    fingerprint: list[str] = []
    for sensor_id in sensor_ids:
        buf = buffers.get(sensor_id)
        spectrum = buf.latest.spectrum if buf is not None and buf.latest is not None else None
        if buf is None or spectrum is None:
            continue
        if buf.cached_payload is None:
            buf.cached_payload = _sensor_payload(spectrum)
        sensors[sensor_id] = buf.cached_payload
        freqs[sensor_id] = spectrum.combined.freq_hz
        fingerprint.append(
            f"{sensor_id}:{buf.buffer_epoch}:{buf.reset_generation}:{buf.spectrum_generation}"
        )
    shared_freq = next(iter(freqs.values()), None)
    if shared_freq is None or all(_same_bins(freq, shared_freq) for freq in freqs.values()):
        top_level_freq = [] if shared_freq is None else shared_freq.tolist()
    else:
        top_level_freq = []
        sensors = {
            sensor_id: {**series, "freq": freqs[sensor_id].tolist()}
            for sensor_id, series in sensors.items()
        }
    return {
        "frame_fingerprint": "|".join(sorted(fingerprint)),
        "freq": top_level_freq,
        "sensors": sensors,
    }
