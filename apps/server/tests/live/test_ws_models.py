"""WebSocket payload projection behavior not covered by generated schema drift checks."""

from __future__ import annotations

import numpy as np
import pytest

from vibesensor.dsp.vibration_strength import empty_vibration_strength_metrics
from vibesensor.live.buffers import SensorBuffer
from vibesensor.live.processor import SignalProcessor


class TestMultiSpectrumFreqDedup:
    """Verify that per-sensor freq is omitted when all sensors share the same axis."""

    @staticmethod
    def _make_processor_with_sensors(
        sensor_data: dict[str, dict[str, list[float]]],
    ) -> SignalProcessor:
        """Create a SignalProcessor and inject fake spectrum data."""
        proc = SignalProcessor(
            sample_rate_hz=800,
            waveform_seconds=8,
            waveform_display_hz=120,
            fft_n=2048,
            spectrum_min_hz=5.0,
            spectrum_max_hz=200.0,
            accel_scale_g_per_lsb=0.004,
        )
        for cid, data in sensor_data.items():
            freq = np.array(data["freq"], dtype=np.float32)
            amp = np.array(data["amp"], dtype=np.float32)
            buf = SensorBuffer(
                data=np.zeros((2048, 3), dtype=np.float32),
                capacity=2048,
                count=100,
            )
            buf.latest_spectrum = {
                "x": {"freq": freq, "amp": amp},
                "y": {"freq": freq, "amp": amp},
                "z": {"freq": freq, "amp": amp},
                "combined": {"freq": freq, "amp": amp},
            }
            buf.latest_strength_metrics = {
                **empty_vibration_strength_metrics(),
                "vibration_strength_db": 5.0,
            }
            buf.spectrum_generation = 1
            proc._buffers[cid] = buf
        return proc

    @pytest.mark.parametrize("sensor_ids", [["aaa"], ["aaa", "bbb"], ["aaa", "bbb", "ccc"]])
    def test_shared_freq_no_per_sensor_freq(self, sensor_ids: list[str]) -> None:
        """When all sensors share the same freq axis, per-sensor freq is absent."""
        freq = [10.0, 20.0, 30.0]
        amp = [0.01, 0.02, 0.03]
        proc = self._make_processor_with_sensors(
            {cid: {"freq": freq, "amp": amp} for cid in sensor_ids},
        )
        result = proc.multi_spectrum_payload(sensor_ids)
        assert result["freq"] == pytest.approx(freq, abs=1e-4)
        assert sorted(result["sensors"]) == sensor_ids
        for cid in sensor_ids:
            assert "freq" not in result["sensors"][cid], (
                f"Sensor {cid} should not have per-sensor freq when axes match"
            )

    def test_mismatch_freq_includes_per_sensor(self) -> None:
        """When sensors have different freq axes, per-sensor freq IS included."""
        proc = self._make_processor_with_sensors(
            {
                "aaa": {"freq": [10.0, 20.0, 30.0], "amp": [0.01, 0.02, 0.03]},
                "bbb": {"freq": [15.0, 25.0, 35.0], "amp": [0.01, 0.02, 0.03]},
            },
        )
        result = proc.multi_spectrum_payload(["aaa", "bbb"])
        # Shared freq should be empty on mismatch
        assert result["freq"] == []
        # Per-sensor freq should be present
        assert "freq" in result["sensors"]["aaa"]
        assert "freq" in result["sensors"]["bbb"]
        assert result["sensors"]["aaa"]["freq"] == pytest.approx([10.0, 20.0, 30.0], abs=1e-4)
        assert result["sensors"]["bbb"]["freq"] == pytest.approx([15.0, 25.0, 35.0], abs=1e-4)
