"""The FFT work on a sensor's snapshot, run without the processor's lock."""

from __future__ import annotations

import time
from dataclasses import replace

import numpy as np

from vibesensor.dsp.fft_analysis import SpectralAnalysisComputer, fill_lost_samples, present_centre
from vibesensor.live.models import ComputedMetrics, MetricsSnapshot

__all__ = ["SignalMetricsComputer"]


class SignalMetricsComputer(SpectralAnalysisComputer):
    """Computes the spectrum of immutable snapshots.

    A block is not filtered, as the post-stop raw replay does not filter it:
    the strength and noise floor a summary row stores are the ones the replay
    would compute, whichever of the two a run's rows come from.
    """

    def compute(self, snapshot: MetricsSnapshot) -> ComputedMetrics:
        started = time.monotonic()
        spectrum = None
        time_range = snapshot.time_range
        block = snapshot.fft_block
        if block is not None:
            lost = np.isnan(block).any(axis=0)
            if lost.any():
                centre = present_centre(lost, self.fft_window) / snapshot.sample_rate_hz
                time_range = replace(time_range, centre_s=time_range.start_s + centre)
            filled = fill_lost_samples(block, self.fft_window)
            if filled is not None:
                spectrum = self.compute_fft_spectrum(filled, snapshot.sample_rate_hz)
        return ComputedMetrics(
            snapshot=snapshot,
            spectrum=spectrum,
            time_range=time_range,
            duration_s=time.monotonic() - started,
        )
