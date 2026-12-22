"""Spectra on one frequency axis are sent with it once; on different ones, each with its own."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest
from test_support.synthetic_samples import live_metrics

from vibesensor.dsp.window_spectrum import WindowSpectrum
from vibesensor.live.buffers import SensorBuffer
from vibesensor.live.processor import SignalProcessor


def _processor(sensor_freqs_hz: dict[str, list[float]]) -> SignalProcessor:
    processor = SignalProcessor(
        sample_rate_hz=800,
        waveform_seconds=8,
        fft_n=2048,
        spectrum_max_hz=200.0,
        accel_scale_g_per_lsb=0.004,
    )
    for sensor_id, freq_hz in sensor_freqs_hz.items():
        metrics = live_metrics()
        assert metrics.spectrum is not None
        combined = WindowSpectrum(
            freq_hz=np.array(freq_hz, dtype=np.float32),
            amp_g=np.full(len(freq_hz), 0.01, dtype=np.float32),
        )
        processor._buffers[sensor_id] = SensorBuffer(
            data=np.zeros((3, 2048), dtype=np.float32),
            capacity=2048,
            count=100,
            latest=replace(metrics, spectrum=replace(metrics.spectrum, combined=combined)),
            spectrum_generation=1,
        )
    return processor


@pytest.mark.parametrize("sensor_ids", [["aaa"], ["aaa", "bbb", "ccc"]])
def test_a_shared_frequency_axis_is_sent_once(sensor_ids: list[str]) -> None:
    processor = _processor(dict.fromkeys(sensor_ids, [10.0, 20.0, 30.0]))

    payload = processor.multi_spectrum_payload(sensor_ids)

    assert payload["freq"] == [10.0, 20.0, 30.0]
    assert sorted(payload["sensors"]) == sensor_ids
    assert all("freq" not in series for series in payload["sensors"].values())


def test_different_frequency_axes_are_sent_per_sensor() -> None:
    freqs_hz = {"aaa": [10.0, 20.0, 30.0], "bbb": [15.0, 25.0, 35.0]}

    payload = _processor(freqs_hz).multi_spectrum_payload(["aaa", "bbb"])

    assert payload["freq"] == []
    assert {name: series["freq"] for name, series in payload["sensors"].items()} == freqs_hz
