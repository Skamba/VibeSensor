"""FFT spectra of three-axis sample blocks, live and in the post-stop raw replay."""

from __future__ import annotations

import sys
import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, cast

import numpy as np
import numpy.typing as npt

from vibesensor.dsp.constants import FFT_MIN_WINDOW_COVERAGE
from vibesensor.dsp.vibration_strength import (
    StrengthRows,
    VibrationStrengthMetrics,
    combined_spectrum_amp_g,
    compute_vibration_strength_db,
    compute_vibration_strength_rows,
)
from vibesensor.dsp.window_spectrum import WindowSpectrum

if TYPE_CHECKING:
    from types import ModuleType

    import pyfftw

__all__ = [
    "AXES",
    "Axis",
    "BlockSpectrum",
    "BoolArray",
    "FloatArray",
    "SpectralAnalysisComputer",
    "fft_window_values",
    "fill_lost_samples",
    "present_centre",
]

type FloatArray = npt.NDArray[np.float32]
type BoolArray = npt.NDArray[np.bool_]

Axis = Literal["x", "y", "z"]

AXES: tuple[Axis, Axis, Axis] = ("x", "y", "z")


@dataclass(frozen=True, slots=True, eq=False)
class BlockSpectrum:
    """A sample block's amplitude spectra (g) on the analysis bins."""

    combined: WindowSpectrum
    axis_amp_g: FloatArray
    """One row per axis, in ``AXES`` order, on the bins of ``combined``."""
    strength: VibrationStrengthMetrics

    def axis(self, axis: Axis) -> WindowSpectrum:
        return WindowSpectrum(
            freq_hz=self.combined.freq_hz, amp_g=self.axis_amp_g[AXES.index(axis)]
        )


# pyFFTW plans own internal aligned I/O buffers and are not safe to call
# concurrently from multiple threads with the same buffer. The processing
# pipeline dispatches per-sensor FFTs across a worker pool, so we keep one
# plan per (axes_count, fft_n) per thread via ``threading.local``. The dict
# itself is guarded by a lock; plan construction is lazy on first use.
_PLAN_CACHE_LOCK = threading.Lock()
_PLAN_CACHE: dict[tuple[int, int], threading.local] = {}
_RFFT_PLAN_FLAGS = ("FFTW_ESTIMATE",)


_PYFFTW_IMPORT_LOCK = threading.Lock()


def _import_pyfftw() -> ModuleType:
    """Import pyfftw without the scipy interfaces it would otherwise load.

    pyfftw's package imports ``pyfftw.interfaces``, which imports
    ``scipy.fftpack`` and ``scipy.fft`` (and with them scipy.special,
    scipy.linalg, numpy.testing, ...) when scipy is installed, only to offer
    drop-in scipy FFT functions. This module uses ``pyfftw.FFTW`` alone, and
    nothing else in the server imports scipy. A ``None`` entry in
    ``sys.modules`` makes that optional import fail, so pyfftw skips them:
    about 17 MB less resident and over a second less on the first FFT on the
    Pi. The entry is removed again, so a later ``import scipy.fftpack`` works.
    """
    with _PYFFTW_IMPORT_LOCK:
        loaded = sys.modules.get("pyfftw")
        if loaded is not None:
            return loaded
        block = "scipy.fftpack" not in sys.modules
        if block:
            sys.modules["scipy.fftpack"] = None  # type: ignore[assignment]
        try:
            import pyfftw
        finally:
            if block and sys.modules.get("scipy.fftpack", ...) is None:
                del sys.modules["scipy.fftpack"]
        return cast("ModuleType", pyfftw)


def _get_rfft_plan(axes_count: int, fft_n: int) -> pyfftw.FFTW:
    """Return a thread-local FFTW rfft plan for shape ``(axes_count, fft_n)``."""
    key = (axes_count, fft_n)
    with _PLAN_CACHE_LOCK:
        tls = _PLAN_CACHE.get(key)
        if tls is None:
            tls = threading.local()
            _PLAN_CACHE[key] = tls
    plan = getattr(tls, "plan", None)
    if plan is None:
        # Imported on the first FFT, not at server start.
        pyfftw = _import_pyfftw()

        input_array = pyfftw.empty_aligned((axes_count, fft_n), dtype=np.float32)
        output_array = pyfftw.empty_aligned(
            (axes_count, fft_n // 2 + 1),
            dtype=np.complex64,
        )
        plan = pyfftw.FFTW(
            input_array,
            output_array,
            axes=(1,),
            direction="FFTW_FORWARD",
            flags=_RFFT_PLAN_FLAGS,
            threads=1,
        )
        tls.plan = plan
    return plan


def fft_window_values(fft_n: int) -> FloatArray:
    """The FFT's Hann window.

    Symmetric, computed like ``scipy.signal.windows.hann(fft_n, sym=True)``
    without importing scipy.signal (seconds of start-up time on the Pi).
    """
    if fft_n <= 1:
        return np.ones(fft_n, dtype=np.float32)
    window = np.full(fft_n, 0.5)
    window += 0.5 * np.cos(np.linspace(-np.pi, np.pi, fft_n))
    return window.astype(np.float32)


def fill_lost_samples(fft_block: FloatArray, fft_window: FloatArray) -> FloatArray | None:
    """Fill the lost samples (NaN) of a ``(3, N)`` FFT block.

    A frame lost on the way leaves its time in the block, so the block spans
    exactly its stated time and a tone keeps its phase across the gap: its peak
    stays on its frequency at the block's time. Lost samples take each axis's
    mean over the samples present, which the FFT removes. The rest is scaled by
    the window energy lost, so the spectrum keeps the signal's power (its noise
    floor exactly; a tone's level to within a few percent). ``None`` when the
    samples present carry under ``FFT_MIN_WINDOW_COVERAGE`` of the window's
    energy.
    """
    lost = np.isnan(fft_block).any(axis=0)
    if not lost.any():
        return fft_block
    energy = np.square(fft_window, dtype=np.float64)
    coverage = float(np.sum(energy[~lost])) / max(float(np.sum(energy)), 1e-12)
    if coverage < FFT_MIN_WINDOW_COVERAGE:
        return None
    mean = np.nanmean(fft_block, axis=1, keepdims=True)
    present = mean + (fft_block - mean) / np.float32(np.sqrt(coverage))
    return np.where(lost, mean, present).astype(np.float32, copy=False)


def present_centre(lost: BoolArray, fft_window: FloatArray) -> float:
    """Where an FFT block's samples present weigh in, in samples from its start.

    Their centroid under the window's energy, which a lost frame pulls away
    from the block's middle (``len(fft_window) / 2`` when none was lost): while
    a tone's frequency changes, the block's peak sits at its frequency there.
    """
    energy = np.square(fft_window, dtype=np.float64) * ~lost
    total = float(np.sum(energy))
    if total <= 0.0:
        return len(fft_window) / 2.0
    return float(np.sum(energy * (np.arange(fft_window.shape[0]) + 0.5))) / total


class SpectralAnalysisComputer:
    """The spectra of ``fft_n``-sample blocks, on the bins from *spectrum_min_hz* to *_max_hz*."""

    def __init__(self, *, fft_n: int, spectrum_min_hz: float, spectrum_max_hz: float) -> None:
        self._spectrum_min_hz = spectrum_min_hz
        self._spectrum_max_hz = spectrum_max_hz
        self.fft_window = fft_window_values(fft_n)
        self._fft_scale = 2.0 / max(1.0, float(np.sum(self.fft_window)))
        # Per sample rate, the analysis bins: a slice of the FFT's bins and
        # their frequencies. Kept, as consumers compare them by identity.
        self._bins: dict[int, tuple[slice, FloatArray]] = {}

    def _analysis_bins(self, sample_rate_hz: int) -> tuple[slice, FloatArray]:
        bins = self._bins.get(sample_rate_hz)
        if bins is None:
            freqs = np.fft.rfftfreq(self.fft_window.size, d=1.0 / float(sample_rate_hz))
            first = int(np.searchsorted(freqs, self._spectrum_min_hz, side="left"))
            stop = int(np.searchsorted(freqs, self._spectrum_max_hz, side="right"))
            bins = (slice(first, max(first, stop)), freqs[first:stop].astype(np.float32))
            # Two threads may both compute a new rate's bins: the first stored are kept.
            bins = self._bins.setdefault(sample_rate_hz, bins)
        return bins

    def freq_slice(self, sample_rate_hz: int) -> FloatArray:
        """The analysis bins' frequencies at *sample_rate_hz*."""
        return self._analysis_bins(sample_rate_hz)[1]

    def _transform(self, blocks: FloatArray) -> npt.NDArray[np.complex64]:
        """The windowed FFT of each row of *blocks*; valid until this thread's next one."""
        plan = _get_rfft_plan(blocks.shape[0], self.fft_window.size)
        np.multiply(blocks, self.fft_window, out=plan.input_array)
        plan()
        return cast("npt.NDArray[np.complex64]", plan.output_array)

    def compute_fft_spectrum(self, fft_block: FloatArray, sample_rate_hz: int) -> BlockSpectrum:
        """The per-axis and combined spectra of a ``(3, fft_n)`` block, and their strength."""
        fft_n = self.fft_window.size
        if fft_block.shape != (len(AXES), fft_n):
            raise ValueError(f"fft_block must have shape (3, {fft_n}), got {fft_block.shape}")
        bins, freq_hz = self._analysis_bins(sample_rate_hz)
        amp: FloatArray = np.abs(
            self._transform(fft_block - np.mean(fft_block, axis=1, keepdims=True))
        )
        amp *= self._fft_scale
        # Single-sided: the DC and Nyquist bins have no mirror image to add.
        amp[:, 0] *= 0.5
        if fft_n % 2 == 0:
            amp[:, -1] *= 0.5
        axis_amp_g = amp[:, bins]
        combined_amp_g = combined_spectrum_amp_g(axis_amp_g).astype(np.float32)
        return BlockSpectrum(
            combined=WindowSpectrum(freq_hz=freq_hz, amp_g=combined_amp_g),
            axis_amp_g=axis_amp_g,
            strength=compute_vibration_strength_db(
                freq_hz=freq_hz, combined_spectrum_amp_g_values=combined_amp_g
            ),
        )

    def combined_spectra(
        self,
        blocks: npt.NDArray[np.float32],
        sample_rate_hz: int,
        *,
        means: FloatArray | None = None,
    ) -> FloatArray | None:
        """Each ``(3, fft_n)`` block's combined amplitudes, bit for bit ``compute_fft_spectrum``'s.

        Of the block in C order, as live hands it over: the mean's summation
        order, and so its last bit, follows the memory layout.

        *blocks* is ``(k, 3, fft_n)`` and is overwritten; *means* is its
        ``np.mean(blocks, axis=2, keepdims=True)`` where the caller has it. The k
        blocks' 3k axes go through one FFT plan and every step runs over all of
        them at once: a fraction of the per-call cost of one block at a time, and
        most of the work runs with the GIL released, beside a thread running
        Python (post-stop raw replay).
        Returns a row per block, on the bins ``freq_slice(sample_rate_hz)``;
        ``None`` when there are none.
        """
        count, fft_n = blocks.shape[0], self.fft_window.size
        if blocks.shape != (count, len(AXES), fft_n):
            raise ValueError(f"blocks must have shape (k, 3, {fft_n}), got {blocks.shape}")
        bins, freq_hz = self._analysis_bins(sample_rate_hz)
        if freq_hz.size == 0:
            return None
        if count == 0:
            return np.empty((0, freq_hz.size), dtype=np.float32)
        blocks -= np.mean(blocks, axis=2, keepdims=True) if means is None else means
        transform = self._transform(blocks.reshape(count * len(AXES), fft_n))
        # The steps of ``compute_fft_spectrum``, on the analysis bins only, in
        # place where they can be.
        amp: FloatArray = np.abs(transform[:, bins])
        amp *= self._fft_scale
        if bins.start == 0:
            amp[:, 0] *= 0.5
        if fft_n % 2 == 0 and bins.stop == transform.shape[1]:
            amp[:, -1] *= 0.5
        if not np.isfinite(amp).all():
            amp = np.where(np.isfinite(amp), amp, np.float32(0.0))
        # Squared in float64 straight from float32 (exact widening), one pass.
        axes = np.square(amp, dtype=np.float64).reshape(count, len(AXES), freq_hz.size)
        # The axes summed in order, as ``np.sum`` over that axis.
        combined = np.add(axes[:, 0], axes[:, 1])
        combined += axes[:, 2]
        combined /= float(len(AXES))
        return np.sqrt(combined, out=combined).astype(np.float32)

    def combined_strengths(self, spectra: FloatArray, sample_rate_hz: int) -> StrengthRows:
        """The strength of each row of *spectra*, as ``compute_fft_spectrum`` has it.

        The rows are combined spectra on the bins ``freq_slice(sample_rate_hz)``.
        """
        return compute_vibration_strength_rows(
            freq_hz=self.freq_slice(sample_rate_hz), spectra=spectra
        )
