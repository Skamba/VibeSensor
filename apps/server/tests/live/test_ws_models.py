"""WebSocket payload projection behavior not covered by generated schema drift checks."""

from __future__ import annotations

import json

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

    def test_shared_freq_no_per_sensor_freq(self) -> None:
        """When all sensors share the same freq axis, per-sensor freq is absent."""
        freq = [10.0, 20.0, 30.0]
        amp = [0.01, 0.02, 0.03]
        proc = self._make_processor_with_sensors(
            {
                "aaa": {"freq": freq, "amp": amp},
                "bbb": {"freq": freq, "amp": amp},
            },
        )
        result = proc.multi_spectrum_payload(["aaa", "bbb"])
        assert result["freq"] == pytest.approx(freq, abs=1e-4)
        # Per-sensor entries should NOT have "freq" key
        for cid in ("aaa", "bbb"):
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

    def test_single_sensor_shared_freq(self) -> None:
        """Single-sensor payloads use shared freq (no per-sensor key)."""
        proc = self._make_processor_with_sensors(
            {
                "aaa": {"freq": [10.0, 20.0], "amp": [0.01, 0.02]},
            },
        )
        result = proc.multi_spectrum_payload(["aaa"])
        assert result["freq"] == pytest.approx([10.0, 20.0], abs=1e-4)
        assert "freq" not in result["sensors"]["aaa"]

    def test_empty_sensors(self) -> None:
        """No sensors → empty payload."""
        proc = self._make_processor_with_sensors({})
        result = proc.multi_spectrum_payload([])
        assert result["freq"] == []
        assert result["sensors"] == {}

    def test_payload_size_reduction(self) -> None:
        """Verify the optimized payload is smaller than old-style duplicated."""
        freq = list(np.linspace(5, 200, 512))
        amp = list(np.random.default_rng(42).random(512) * 0.1)
        proc = self._make_processor_with_sensors(
            {
                "aaa": {"freq": freq, "amp": amp},
                "bbb": {"freq": freq, "amp": amp},
                "ccc": {"freq": freq, "amp": amp},
            },
        )
        result = proc.multi_spectrum_payload(["aaa", "bbb", "ccc"])
        serialized = json.dumps(result)
        # With 3 sensors × 512 freq values, old approach would have ~3×512 extra
        # floats. New approach has only 1×512. Verify shared freq is non-empty.
        assert len(result["freq"]) == 512
        for cid in ("aaa", "bbb", "ccc"):
            assert "freq" not in result["sensors"][cid]
        # The serialized size should be noticeably smaller than having freq
        # duplicated per-sensor. Build a "duplicated" version for comparison.
        dup_result = json.loads(serialized)
        for cid in ("aaa", "bbb", "ccc"):
            dup_result["sensors"][cid]["freq"] = freq
        dup_serialized = json.dumps(dup_result)
        assert len(serialized) < len(dup_serialized)
        # Should save at least 2 sensors worth of freq data
        saved_bytes = len(dup_serialized) - len(serialized)
        assert saved_bytes > 1000, f"Expected significant savings, got {saved_bytes} bytes"
