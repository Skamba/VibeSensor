#!/usr/bin/env python3
"""Show which out-of-band tones fold into the analysis band (digital chain only).

A developer tool, not part of the server. Run it with the repo venv::

    .venv/bin/python tools/dev/characterize_aliasing.py
    .venv/bin/python tools/dev/characterize_aliasing.py --sample-rate-hz 400 --fft-n 1024

See "Aliasing" in docs/simulator_realism.md.
"""

from __future__ import annotations

import argparse
import math

import numpy as np

from vibesensor.dsp.constants import (
    FFT_N,
    SAMPLE_RATE_HZ,
    SPECTRUM_MAX_HZ,
    SPECTRUM_MIN_HZ,
)
from vibesensor.dsp.fft_analysis import SpectralAnalysisComputer

MAX_INPUT_HZ = 2400


def alias_frequency_hz(input_hz: float, sample_rate_hz: int) -> float:
    """Fold *input_hz* into the [0, fs/2] alias band for sample rate *fs*."""
    nyquist = sample_rate_hz / 2
    return abs((input_hz + nyquist) % sample_rate_hz - nyquist)


def find_alias_intervals(
    sample_rate_hz: int, band_min_hz: float, band_max_hz: float
) -> list[tuple[int, int]]:
    """Input-frequency intervals above Nyquist, to 1 Hz, that fold into the analysis band."""
    intervals: list[tuple[int, int]] = []
    for f_hz in range(sample_rate_hz // 2 + 1, MAX_INPUT_HZ + 1):
        if not band_min_hz <= alias_frequency_hz(f_hz, sample_rate_hz) <= band_max_hz:
            continue
        if intervals and intervals[-1][1] == f_hz - 1:
            intervals[-1] = (intervals[-1][0], f_hz)
        else:
            intervals.append((f_hz, f_hz))
    return intervals


def detected_peak(
    computer: SpectralAnalysisComputer, input_hz: float, sample_rate_hz: int, fft_n: int
) -> tuple[float, float]:
    """Run a 1 g tone through the server's FFT; return its in-band peak (Hz, g)."""
    t = np.arange(fft_n, dtype=np.float32) / np.float32(sample_rate_hz)
    block = np.zeros((3, fft_n), dtype=np.float32)
    block[0] = np.sin(np.float32(2 * math.pi) * np.float32(input_hz) * t)
    combined = computer.compute_fft_spectrum(block, sample_rate_hz).combined
    peak = int(np.argmax(combined.amp_g))
    return float(combined.freq_hz[peak]), float(combined.amp_g[peak])


def _fmt_hz(value: float) -> str:
    return f"{value:.3f}".rstrip("0").rstrip(".")


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--sample-rate-hz", type=int, default=SAMPLE_RATE_HZ)
    parser.add_argument("--fft-n", type=int, default=FFT_N)
    parser.add_argument("--spectrum-min-hz", type=float, default=SPECTRUM_MIN_HZ)
    parser.add_argument("--spectrum-max-hz", type=float, default=SPECTRUM_MAX_HZ)
    args = parser.parse_args()
    fs, fft_n = args.sample_rate_hz, args.fft_n
    band_min_hz, band_max_hz = args.spectrum_min_hz, args.spectrum_max_hz

    print("Current digital-chain alias characterization")
    print()
    print(f"sample_rate_hz     : {fs}")
    print(f"nyquist_hz         : {_fmt_hz(fs / 2)}")
    print(f"fft_n              : {fft_n}")
    print(f"fft_window_s       : {fft_n / fs:.3f}")
    print(f"bin_spacing_hz     : {fs / fft_n:.6f}")
    print(f"analysis_band_hz   : {_fmt_hz(band_min_hz)}-{_fmt_hz(band_max_hz)}")
    print(f"scan_max_input_hz  : {MAX_INPUT_HZ}")
    print()
    print("Out-of-band input intervals that fold into the current analysis band:")
    intervals = find_alias_intervals(fs, band_min_hz, band_max_hz)
    for start, end in intervals:
        aliases = [alias_frequency_hz(f_hz, fs) for f_hz in range(start, end + 1)]
        print(
            f"  {start}-{end} Hz -> aliases to "
            f"{_fmt_hz(min(aliases))}-{_fmt_hz(max(aliases))} Hz"
        )
    if not intervals:
        print("  none")
    print()
    print("Representative tones through the current FFT path:")
    print("  input_hz  alias_hz  in_band  detected_peak_hz  detected_peak_amp_g")
    computer = SpectralAnalysisComputer(
        fft_n=fft_n, spectrum_min_hz=band_min_hz, spectrum_max_hz=band_max_hz
    )
    examples = {fs / 2 + 50}
    for start, end in intervals[:2]:
        examples |= {start, (start + end) / 2, end}
    for input_hz in sorted(examples):
        alias_hz = alias_frequency_hz(input_hz, fs)
        in_band = "yes" if band_min_hz <= alias_hz <= band_max_hz else "no "
        peak_hz, peak_amp_g = detected_peak(computer, input_hz, fs, fft_n)
        print(
            f"  {_fmt_hz(input_hz):>8}  {_fmt_hz(alias_hz):>8}  {in_band:>7}  "
            f"{_fmt_hz(peak_hz):>16}  {peak_amp_g:>19.6f}"
        )
    print()
    print(
        "Interpretation: any unfiltered physical vibration above Nyquist that lands in the "
        "listed input intervals can appear as a false in-band peak after sampling."
    )
    print(
        "This tool characterizes the digital chain only. Confirm the real front-end with "
        "hardware sweep tests before claiming anti-alias performance."
    )


if __name__ == "__main__":
    main()
