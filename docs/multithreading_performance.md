# Threads and Performance

What runs on which thread, what it costs, and what was tried and dropped. The target is a
Raspberry Pi 3 A+: a 512 MB board that leaves Linux about 473 MB, with the live server running
beside every analysis. Memory, not CPU, is usually the limit.

## What runs where

| Work | Thread |
|---|---|
| HTTP, WebSocket, UDP ingest | the asyncio event loop |
| Live spectra | one worker thread per tick; sensors one after the other |
| Post-analysis | one daemon thread (`analysis/post_analysis.py`), one run at a time |
| FFTs of the raw replay | two helper threads, only during an analysis |
| Reports | rendered on demand from the stored analysis |

**Live spectra.** The processing loop (`live/processing_loop.py`) computes the sensors with fresh
data. A sensor's samples are copied under a lock, computed without it, and committed under it if
the buffer is still the same one, so ingest waits only briefly. One sensor's failure does not stop
the others. The loop ticks every 250 ms, or faster with few sensors, at a duty cycle of at most
50 %.

There is no thread pool on purpose. The work is many small NumPy calls that hold the GIL: on an x86
host 8 sensors take about 9 ms one after the other and took 53-56 ms on four threads. The live
tick's FFT and strength take 4.1 ms on the Pi.

**UDP ingest** is I/O-bound: it appends to a buffer behind a bounded queue, which logs what it has to
drop.

## Post-analysis

Most of the cost was Python work per window, so it is cut by handling windows together as arrays:
samples, peaks, order matches and line reads are all columns ([analysis_pipeline.md](analysis_pipeline.md)).

**Every speed-up so far kept the stored analysis byte-identical,** checked on a 30-minute drive, the
benchmark and the seed matrix. Hold a new one to the same check. A change that alters the analysis
must earn at least 15 % of the total.

The raw replay computes 64 windows per FFT chunk on two threads and takes their strengths 128 at a
time on the analysis thread. Each FFT thread has its own plan and the chunks are taken in order, so
every spectrum is the same.

### Cost of a 30-minute, 4-sensor drive

| Host | Post-analysis | Peak memory |
|------|---------------|-------------|
| Pi 3 A+, 32-bit (`nice -n 10`) | 26.4 s (replay 5.7 s) | 134 MB; at least 225 MB stays free |
| x86 host, 4 cores | 1.3 s | 168 MB |

The Pi figure predates the last three steps (drive table, sample columns, order matches as
columns), which took the x86 figure from 2.3 s to 1.3 s. The Pi has not been measured since.

Reading that run back on the Pi: details 2.7 s, insights 3.5 s, the run list 0.43 s, and the PDF
0.95 s, or 0.35 s once cached. Most of it is rebuilding and validating about 24,000 matched points.

### Choices worth knowing

- **pyFFTW is imported without its SciPy interfaces** (`_import_pyfftw`). Its package otherwise loads
  about 140 SciPy modules the server never uses: 17 MB, and 1.3 s against 0.04 s for the first FFT
  on the Pi.
- **Two FFT threads, three chunks queued.** The second thread saves 1.7 s of the replay for about
  6 MB.
- **64 windows per chunk.** 32 was 2 s slower on the Pi and saved 2 MB; 128 gained nothing for more
  memory.
- **msgspec decodes and writes the stored JSON.** The loader decodes only the fields the analysis
  reads.
- **Headless boot.** `gpu_mem=16` without the display driver gives Linux 473 MB instead of about
  425 MB, and left 213-218 MB free during an analysis instead of 176-177 MB.

## Tried and not kept

**Processes and threads**

- Three forked processes for order matching saved 21 s, when matching still took much longer, but
  each child dirtied 30-45 MB of shared pages through reference counts. That left 54-100 MB free, and
  forking a threaded server is fragile.
- Order matching on a thread pool, and the replay's strengths on worker threads: no gain or slower,
  because of the GIL.
- A longer `sys.setswitchinterval` would slow the live server too.

**The replay's FFT**

- `FFTW_MEASURE` plans: 29 s to plan on the Pi, no faster, not bit-identical.
- `scipy.fft` on float32: 14.7 ms a chunk against FFTW's 10.7 ms. Float64 FFTs: 18-20 ms, and not
  bit-identical.
- Decimation, a zoom FFT, or Goertzel at the order lines: the FFT itself is only a few seconds of the
  Pi's total, under the 15 % bar.
- Gathering each window with a fancy index cost 3.7 s. A `sliding_window_view` over a whole buffer is
  refused by the Pi's 32-bit NumPy.

**Decoding**

- All rows' peaks as one JSON array was slower than row by row. A msgspec `Struct` converted
  afterwards was twice as slow as decoding into the dataclass.

### 64-bit, numba and free-threading

Measured on the Pi 3 A+ in October 2026 with the same drive, server idle, at the code of that time.
None is clearly faster, and all cost memory that recording needs.

| Variant | Post-analysis | Peak memory | Least free | Output |
|---------|---------------|----------|------------------|--------|
| armhf (32-bit), Python 3.13 (shipped) | 37.5-37.7 s | 162 MB | 213-218 MB | reference |
| arm64 (64-bit), Python 3.13 | 36.8-39.5 s | 207-216 MB | 122-139 MB | identical |
| arm64, Python 3.14 (GIL) | 38.0-40.6 s | 208-217 MB | 114-123 MB | identical |
| arm64, numba 0.68, one kernel, cache warm | 41.8-42.2 s | 262-274 MB | 90-103 MB | identical |
| arm64, numba, first run (compiles) | 51.8 s | 269 MB | 91 MB | identical |
| arm64, free-threaded 3.14t, 1 thread | 39.0-40.8 s | 238-243 MB | 85-93 MB | float-level differences, same verdicts |
| arm64, free-threaded 3.14t, 2 threads | 35.4-36.6 s | 260-263 MB | 60-61 MB | as 1 thread |
| arm64, free-threaded 3.14t, 4 threads | 39.7 s | 267 MB | 31 MB (swapping) | as 1 thread |

- **64-bit** does not help because the cost left is interpreter work, not wide numeric kernels, and
  every Python object is larger.
- **numba** has no 32-bit ARM wheels. It costs about 100 MB to load and 6.2-6.6 s per process for
  cached kernels, to save about 1 s.
- **Free-threading** scales poorly here, and pyFFTW has no wheels for it.

The prototypes are on the unmerged branch `exp64-jit`.

## Benchmarks

See "Performance benchmarks" in [testing.md](testing.md#performance-benchmarks).
