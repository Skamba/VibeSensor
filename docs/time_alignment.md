# Multi-Sensor Time Alignment

## Problem

When the system compares data from multiple sensors (spectrum overlay,
strongest-location ranking), each
sensor's analysis window must cover the **same real-world time interval**.
Without alignment, a sensor that received data 5 seconds ago could be
compared against one that received data now, producing misleading
differences that are really just timing artefacts.

## Root Cause (Confirmed)

Prior to this change, each sensor's analysis window was selected
independently as the "last N samples" from its circular buffer.  No
mechanism ensured that these windows overlapped in wall-clock time.
The timing metadata available per frame (`t0_us`) was tracked in the
registry for jitter/drift monitoring but **never propagated** to the
processing buffer or alignment logic.

## Solution

### 1. Sensor Clock Synchronisation (`CMD_SYNC_CLOCK`)

The server measures each sensor's clock offset and tells the sensor which
offset to apply; the sensor never computes one itself. Every exchange is a
`CMD_SYNC_CLOCK` command answered by an ACK carrying the sensor's raw device
time when it received the command and when it answered. From those and its own
send and receive times the server estimates the offset (server minus device
time) and the round trip, and keeps or replaces its current offset as described
below.

| Layer | Behaviour |
|-------|-----------|
| Protocol | `CMD_SYNC_CLOCK = 2`, 33 bytes: the 13-byte command header, then `server_time_us` (u64, the server's monotonic time at send), `applied_offset_us` (i64, the offset the sensor is to add to its clock) and `round_trip_us` (u32, the round trip behind that offset; zero for an exchange that only measures). Its ACK (29 bytes) adds `device_receive_us` and `device_send_us`, raw device time (see `docs/protocol.md`). |
| Firmware (ESP) | On receipt it notes its device time, applies `applied_offset_us` to every `t0_us` it stamps from then on only when `round_trip_us > 0` (`firmware/esp/src/runtime_transport.cpp`), and answers with the two device timestamps. |
| Server registry | `SensorRegistry.update_from_ack()` turns the ACK into an offset estimate and round trip, rejects slow exchanges, slews the applied offset, and marks the sensor clock-synced once it acknowledges a command that carried an offset with a round trip above zero. |
| Server control plane | `UDPControlPlane.broadcast_sync_clock()` sends the command to every active sensor; `send_sync_clock()` sends it to one, carrying the current offset and its round trip. A HELLO or DATA from a sensor that is not on the server clock, or a HELLO from one that was silent for over 1 s, starts an exchange at once, and the ACK of its first (measuring) exchange triggers the exchange that carries the offset. |
| Processing loop | Calls `broadcast_sync_clock()` every `CLOCK_SYNC_INTERVAL_S` (2 s) of monotonic time, independent of the tick rate, on the event loop like every other send on the control transport: the transport is not thread-safe, and an exchange is marked as pending before the sensor's ACK, handled on the loop, can arrive. |

After synchronisation all sensors report `t0_us` relative to the
server's monotonic clock, making timestamps directly comparable across
sensors.

Sensors apply the offset from their second exchange. Both exchanges run as soon
as a sensor that is not on the server clock says HELLO or sends DATA, so a newly
connected sensor stamps on the server clock within two round trips, before its
first frame; waiting for two broadcasts used to leave it unsynced for 2–4 s, which
raw capture drops (a recording started right after the sensors, or a sensor that
reconnected mid-run, lost that much raw-backed analysis plus one FFT window).
DATA matters in two cases HELLO misses: a sensor keeps streaming across a server
restart and says HELLO only every 2 s (the server predicts its control port from
its MAC, see `docs/protocol.md`), and a reboot shows only in the first DATA after
the sensor's HELLO. One exchange runs at a time per sensor; one unacknowledged
for 0.5 s is presumed lost and the next HELLO or DATA starts another. A HELLO
from a sensor that was silent for over 1 s, longer than a streaming sensor ever
is, starts an exchange at once. Until the server notices the reboot, that
exchange still carries the previous boot's offset; the sensor applies it and
stamps frames seconds in the past, which after a session shorter than 2 s do not
rewind far enough to reveal the reboot. The acknowledgement measures an offset
more than 2 s larger, which only a reboot explains, so the registry starts a new
session and sends the fresh offset at once, before the sensor's first frame. The 2 s broadcast interval leaves room under the two age limits that depend on it: the registry's 8 s
slow-exchange hold (about three slow exchanges in a row are skipped before an
old estimate is replaced) and the 15 s sync-age limit of the raw-capture proof
(several lost exchanges in a row still leave a sensor `verified` at its latest chunk).
Only the server schedules exchanges; firmware and simulator just answer them,
so the interval changes without re-flashing sensors. The loop used to count
ticks for a nominal ≈5 s, which the 10 Hz low-load fast path (up to 8 sensors)
turned into ≈2 s; the schedule is now timed, so sensor count and CPU load no
longer change it.

### 2. Per-Buffer Timing Metadata

`SensorBuffer` now stores:

| Field | Purpose |
|-------|---------|
| `last_ingest_mono_s` | Server monotonic time of the most recent ingest. |
| `last_t0_us` | Sensor-clock timestamp (µs) of the most recently ingested frame. After `CMD_SYNC_CLOCK` this is server-relative. |
| `samples_since_t0` | Samples ingested since `last_t0_us` was recorded. |

`ingest()` accepts an optional `t0_us` parameter; the UDP data
receiver passes `msg.t0_us` through once the sensor is clock-synced. Before
that, `t0_us` is the sensor's own uptime, so the buffer keeps using server
arrival time.

A synced chunk stamped later than the buffer's newest sample ends (by at least
half a sample) follows frames lost on the way: the buffer writes their samples
as NaN before it, so every sample keeps its place in time and the FFT block is
exactly the newest `fft_n` samples' worth of time. Before the server stacked
the frames that arrived, so a block over a lost frame reached further back
than its stated range, and its tone was spliced out of phase at the gap. The
live compute fills the lost samples (`fill_lost_samples()`, see
`docs/intake_buffering.md`) and reports no spectrum for a block with under 30 % of
its window energy present (`FFT_MIN_WINDOW_COVERAGE`).

### 3. Analysis Time-Range Computation

`SensorBuffer.newest_time_range()` returns an `AnalysisTimeRange`
(`start_s`, `end_s`, `synced`, `centre_s`) for the newest FFT block (`fft_n` samples,
2.56 s at 800 Hz): the spectrum, its peaks and the vibration strength describe
only that block, not the longer waveform buffer. The metrics computed from the
block carry it (`ComputedMetrics.time_range`, read through
`SignalProcessor.latest_metrics()`). The recorder uses it to place each sample row on the
timeline, to take the row's speed at the spectrum's time (`centre_s`: the
window's midpoint, or where frames were lost, where the samples present weigh
in under the FFT window, `present_centre()`), and to skip rows
whose synced window still starts before the recording did (that vibration was
measured before the user pressed start, and the raw capture cannot replay it).
The speed is the live reading (GPS or OBD-II) within
1 s (`_ALIGNMENT_TOLERANCE_S` in `speed/timed_observation.py`) of that time, interpolated between two
readings around it. Without one the row stores no speed and the source
`gps_unaligned` / `obd2_unaligned`, never the typed-in fallback speed, which
only stands in on the live view; the analysis leaves such rows out of order
matching and warns (`speed_missing`) when they are at least 5 % of the run.
A run where no row moved on a speed still names its source from these rows:
the report's test conditions read "GPS (no fix during the run)" or
"OBD (no speed received)" (`run_speed_source`).
A no-fault report lists those seconds under "Not covered"; with live speed for
under 35 % of the run no road-speed source can be checked (`speed_missing`
source checks), so the run reads "No result", never "ruled out".
GPS readings of 0.0 go into the reading history at once: only the live speed
waits for three in a row before it drops to zero, so a stop is recorded at zero
from its first fix:

- **Synced path** (preferred): When `last_t0_us > 0`, the window end is
  computed from the sensor timestamp plus the frame duration.  The
  start is `end − window_duration`.
- **Fallback path**: Uses `last_ingest_mono_s` (server arrival time)
  and the buffer sample count to estimate the window.

### 4. Persisted Raw Replay

Post-stop raw replay now uses the persisted raw chunk timeline instead
of assuming that summary-sample `t_s` starts at raw sample index zero.
Raw-capture manifests store the run anchor plus **per-sensor clock-sync
proof** as it stood when each sensor's latest chunk arrived (silence
between a sensor's last chunk and Stop, or its eviction, does not count):

- whether the sensor `t0_us` was proven to be in the server monotonic
  clock domain,
- the last successful sync-ack monotonic timestamp,
- the applied offset and measured RTT,
- the proof status (`verified`, `stale_sync`, `high_rtt`,
  `timing_unreliable`, `missing_sync`, or `missing_registry_record`).
  `timing_unreliable` means the sensor was synced but the server-side
  timing guard (see "Sensor timing guard" below) flagged its stamps as
  falling behind real time or its delivered rate as off from the declared one.

Raw capture only stores chunks stamped on the server clock. The registry
marks a sensor clock-synced once the sensor acknowledges a sync command
that carried an offset to apply (the second exchange). The firmware stamps a
frame when it queues it and sends the queue stop-and-wait, holding frames in
the queue for up to 3 s, so frames queued just before the offset was applied can
still arrive after the acknowledgement, on bare device time. The registry
spots them because they continue the sensor's device timeline (the previous
device-time frame's `t0_us` plus one frame duration per sequence step, across
at most 8 steps of lost frames), whereas frames stamped after the offset was applied are the offset
away from it. Judging by arrival time instead fails at car start, when the Pi
and the sensors boot together and a device timer reads within a second or two
of server time: a synced frame held back by a retransmission then looks like
device time and was dropped. Chunks a sensor sends before the sync are dropped — the live
view still uses them — so each sensor's raw capture starts at its first
synced chunk and summary rows from before it are simply not raw-backed. On a
clean network every recorded row of a sensor that synced before the start is
raw-backed, so the report's data-quality checks all pass. A
sensor reboot forgets its sync until it re-syncs.

Sensors apply every offset the server sends, so a changed estimate steps their
`t0_us`. An exchange delayed on either side (a scheduling stall, a Wi-Fi retry)
has an inflated round trip and an offset error of up to half of it, so the
registry keeps its current offset when an exchange's round trip exceeds twice
(and by more than 1 ms) the round trip behind that offset, unless that offset
is older than 8 s. Accepted exchanges still differ by up to half their round
trip in either direction, and a step beyond 0.75 sample breaks the raw timeline
(see below); with a re-sync every 2 s and 2.56 s FFT windows, every window
crosses one. So once a sensor stamps with an offset, each new estimate moves it
by at most 200 µs (`_MAX_SLEW_US` in `ingest/clock_sync.py`, under the timeline tolerance even at
3200 Hz, and enough for 100 ppm of crystal drift). Only an offset that an
exchange proves wrong by more than 5 ms beyond that exchange's half round trip
(a first estimate from a stalled exchange) is replaced outright. Before this,
the noise of each estimate went straight into the stamps: under CPU load
re-syncs stepped them by milliseconds and short runs replayed no raw window at
all (`raw_capture_mode: summary_only`). On the Pi, with a ~9 ms Wi-Fi round
trip, re-syncs stepped them by 0.6–4.2 ms, so every run with zero loss still
reported replay gaps and overlaps and the frame-integrity warning.

The manifest's sample-rate proof takes the median rate of consecutive chunks in
`t0_us` order. A dropped chunk or a remaining clock step breaks one of those
steps; replay records it as a gap or overlap (beyond 0.75 sample) and skips
only the windows that cross it, however many there are. Windows between breaks
hold the same samples the live spectra used, so there is nothing to gain from
dropping a whole sensor with many breaks: a lossy or congested sensor keeps its
intact windows raw-backed. A window that crosses a lost frame keeps its live
spectrum, whose samples sit at their times with the lost ones filled (section 2).

Replay only treats `t0_us` as server-monotonic when that proof is
explicitly `verified`. Older artifacts without the per-sensor proof, or
newer artifacts whose proof is stale/missing/high-RTT/timing-unreliable, fall back to the
persisted summary sample instead of guessing raw alignment. Gaps,
overlaps, dropped chunks, and other incomplete raw coverage still fall
back per window and emit deterministic warnings.

### 5. Simulator Parity

`vibesensor-sim` follows the same contract as the firmware: it streams
only after `HELLO_ACK`, answers `CMD_SYNC_CLOCK` with the sync-clock ACK
(device receive/send timestamps), applies the server offset once a sync
carries a measured RTT, and stamps `t0_us` from a per-sensor sample clock
(device timer with a few tens of ppm drift) rather than from send time.
Simulator recordings are therefore raw-backed like real sensors. As with
real hardware, the offset is applied from the second sync exchange, which
follows the first as soon as its ACK arrives (both start at the sensor's
HELLO); a recording that catches a sensor before that drops its pre-sync
chunks and replays from its first synced chunk.

### 6. Sensor Timing Guard

A sync offset only maps the sensor's clock onto the server clock; it does not
prove the sensor stamps its samples correctly. Firmware that stamped `t0_us`
from a nominal 800 Hz schedule while its ADXL345 delivered ~740 samples/s
fell ~55 ms per second behind real time; summary rows were then skipped (their
analysis window started before the run) and a 15 s recording ended with no
samples. The registry therefore checks every synced sensor in 20 s windows of
receive time (`vibesensor/ingest/sensor_timing.py`):

- **arrival lag**: receive time minus the time of the frame's last sample, as
  the window minimum (strips Wi-Fi and retransmit delays). Above 3.5 s
  (frames are held back at most 3 s, plus retransmits), or more than 0.25 s
  ahead, the state is `timestamp_lag`.
- **effective rate**: samples delivered per second of receive time, frames
  lost in transit counted from sequence gaps. More than 2 % off the declared
  rate is `rate_mismatch`.

A window starts only after the stream has run 5 s without a gap of more than
1 s, counted from the first synced frame. Right after the sensor connects,
reconnects or is synced, and after any interruption, its stop-and-wait queue
still holds up to 3 s of frames that drain faster than real time. A window
anchored in that drain counted too many samples (3.75 % for 0.75 s of
backlog), and a server restart showed `sensor_rate_mismatch` for its first
window. A sensor that really is off-rate is flagged 25 s after it is synced;
the ~740 samples/s firmware above shows `rate_mismatch` from then on and
`timestamp_lag` once its stamps are 3.5 s behind.

A sensor that loses Wi-Fi keeps sampling. Once it is back (it retries at least
every 10 s) it sends the frames it queued in the last 3 s, in order and with
their own `t0_us`: raw capture places them on the timeline, and a recorded row
built from them takes the speed at its analysis window's time. Only the live
view runs that far behind until the backlog has drained, which takes well
under a second on a healthy link. A link too slow to drain it keeps the sensor
up to 3 s behind; its stamps are still right, so that is not `timestamp_lag`.

A flagged sensor shows up as the health degradation reason
`sensor_timestamp_lag` / `sensor_rate_mismatch` (with per-sensor
`timing_state`, `timing_min_lag_ms` and `effective_sample_rate_hz` under
`ingest.sensors`), fails the `sensors_ready` capture-readiness check with
`sensor_timing_unreliable`, and gets the raw-capture clock proof
`timing_unreliable`. A run that still ends without samples is recorded in
History with the error "No samples collected during run".

The firmware side (`firmware/esp/lib/sample_timing/sample_timing.h`) stamps
each sample from the sensor's measured period, locked to the ESP clock, and
resamples onto an exact grid of the declared rate, so `t0_us` is the real time
of the frame's first sample and the declared rate is the delivered one.

## Fallback Behaviour

| Scenario | Behaviour |
|----------|-----------|
| Sensor has no `t0_us` yet (pre-sync) | Falls back to server arrival time for its analysis time range. |

## How to Run the Tests

```bash
# Focused alignment tests:
python -m pytest apps/server/tests/live/test_time_alignment.py -v

# Full backend suite:
pytest -q apps/server/tests
```
