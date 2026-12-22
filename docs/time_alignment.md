# Multi-sensor time alignment

Comparing sensors, or a sensor with the car's speed, is only meaningful when
their analysis windows cover the same real time. So every sensor stamps its
frames (`t0_us`, the time of the first sample) on the server's monotonic clock.
This page explains how a sensor gets there and what happens when it does not.
The wire format is in [protocol.md](protocol.md).

## Clock sync

The server measures each sensor's clock offset and tells the sensor what to
add; the sensor never works out an offset itself. One exchange is a
`CMD_SYNC_CLOCK` and its ACK, which carries the raw device time at receipt and
at answer. From those and its own send and receive times the server gets the
offset (server minus device time) and the round trip.

- The first exchange only measures (`round_trip_us` 0). The second carries the
  offset; once the sensor acknowledges it, the sensor counts as synced.
- Both run back to back as soon as an unsynced sensor says HELLO or sends DATA,
  so a new sensor is synced within two round trips. DATA must be able to start
  it too: a sensor keeps streaming across a server restart and says HELLO only
  every 2 s, and a reboot can show first in DATA.
- After that the server repeats the exchange every 2 s for every active sensor.
  The interval is timed, not counted in ticks, so load does not change it. It
  stays well inside the two limits that depend on it: 8 s for holding on to an
  old offset and 15 s for the raw-capture proof, both below.
- One exchange per sensor runs at a time. One unanswered for 0.5 s is presumed
  lost.
- Only the server schedules exchanges. Firmware and simulator just answer, so
  the timing can change without flashing sensors.

### Keeping the offset steady

A step in the offset steps `t0_us`, and more than 0.75 sample breaks the raw
timeline (below). With a sync every 2 s and 2.56 s FFT windows, every window
crosses one. So:

- An exchange delayed on either side has an offset error of up to half its
  round trip. It is ignored when its round trip is over twice, and over 1 ms
  more than, the one behind the current offset, unless that offset is 8 s old.
- An accepted exchange moves the offset by at most 200 µs. That is under the
  tolerance even at 3200 Hz, and follows 100 ppm of crystal drift.
- An offset proven wrong by more than 5 ms beyond the exchange's half round trip
  is replaced at once: slewing it out would take minutes.

Without the slew limit, a Pi with a 9 ms Wi-Fi round trip stepped the stamps by
0.6-4.2 ms per sync, and runs without any loss still reported gaps.

### Reboots

A reboot restarts the device clock. The server sees it when `t0_us` jumps back
more than 2 s, or when sequence numbers restart. A session shorter than 2 s
cannot jump back that far, and the sensor may meanwhile have applied the offset
of its previous boot. So a HELLO after more than 1 s of silence starts an
exchange at once, and a measured offset more than 2 s larger than the current
one also means a reboot. Either way the sensor starts a new session: its live
buffer is flushed and it is synced afresh.

### Frames queued before the sync

The firmware stamps a frame when it queues it and may hold it up to 3 s, so
frames on bare device time can still arrive after the sync was acknowledged.
The server recognises them because they continue the device timeline: the
previous such frame's time plus one frame per sequence step, over at most 8 lost
frames. Judging by arrival time does not work: when the car starts, Pi and
sensors boot together and the two clocks differ by only a second or two.

## The time of a spectrum

A live spectrum describes only its FFT block, the newest 2.56 s, not the 8 s
buffer. Its end comes from the sensor's stamps once synced, and from the arrival
time before that. A frame lost on the way leaves its samples missing at their
place, so the block always spans exactly its stated time.

The recorder uses that time for each stored row:

- The row's speed is the GPS or OBD-II reading at the middle of the block (or
  where the samples present weigh in, when frames were lost), interpolated
  between the readings around it.
- A reading more than 1 s away does not count. The row then stores no speed and
  the source `gps_unaligned` or `obd2_unaligned`, never the typed-in fallback
  speed, which only stands in on the Live page. The analysis leaves such rows
  out of order matching; see `speed_missing` in
  [analysis_pipeline.md](analysis_pipeline.md).
- A GPS reading of 0.0 goes into this history at once. Only the live speed waits
  for three in a row, because some receivers report a single 0.0 while driving.
  So a stop is stored at zero from its first fix.
- A synced block that starts before the recording did is not stored: that
  vibration happened before the user pressed Start.

## Raw capture

Raw capture stores only chunks stamped on the server clock. Chunks from before
a sensor's sync are used live but not stored, so its raw capture starts at its
first synced chunk.

The manifest keeps a proof of each sensor's sync, taken when its latest chunk
arrived (silence before Stop does not count against it):

| State | Meaning |
|-------|---------|
| `verified` | Synced at most 15 s earlier with a round trip of at most 50 ms |
| `stale_sync`, `high_rtt` | One of those limits is exceeded |
| `timing_unreliable` | Synced, but the timing check below failed |
| `missing_sync`, `missing_registry_record` | Never synced, or unknown to the server |

Replay trusts a sensor's stamps only when the state is `verified`. Otherwise the
analysis uses the stored rows for that sensor and warns; it never guesses an
alignment.

Within a verified sensor, consecutive chunks that do not join within 0.75 sample
are a gap or an overlap. Only the windows that cross one fall back to their
stored row; however many breaks there are, the intact windows stay raw-backed.
The sample rate is the median over consecutive chunks, so a lost chunk does not
shift it.

## Sensor timing check

Sync proves where the sensor's clock is, not that the sensor stamps its samples
well. Firmware once stamped from a nominal 800 Hz schedule while the ADXL345
delivered about 740 samples/s. It fell 55 ms behind every second, and a 15 s
recording ended without usable samples. So the server checks every synced sensor
over 20 s windows:

| State | Rule |
|-------|------|
| `timestamp_lag` | Even the fastest frame of the window arrived more than 3.5 s after its last sample (frames are held at most 3 s, plus retransmits), or over 0.25 s before it |
| `rate_mismatch` | Samples delivered per second are over 2 % off the declared rate; frames lost on the way count as delivered |

A window starts only after 5 s of streaming without a silence of over 1 s.
Before that the sensor's queue drains faster than real time and would look like
a high rate. A bad sensor is therefore flagged 25 s after its sync.

A flagged sensor gives the health reason `sensor_timestamp_lag` or
`sensor_rate_mismatch` (with its measurements under `ingest.sensors`), blocks
Start with `sensor_timing_unreliable`, and has the raw proof `timing_unreliable`.

A sensor that lost Wi-Fi is not a bad sensor. It keeps sampling, reconnects
(retrying at least every 10 s) and sends the last 3 s it queued, with their own
stamps. Recording places them correctly; only the Live page runs behind, usually
for under a second.

The firmware side (`firmware/esp/lib/sample_timing/sample_timing.h`) measures the
sensor's real sample period against the ESP clock and resamples onto an exact
grid of the declared rate, so the declared rate is the delivered one.

`vibesensor-sim` follows the same rules as the firmware, with a few tens of ppm
of drift, so its recordings are raw-backed too.
