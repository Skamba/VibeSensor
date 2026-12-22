# Live path: UDP intake, buffers, spectra, WebSocket

How a sensor frame becomes a live spectrum in the browser, and what happens
when a step falls behind. Clocks and window times are in
[time_alignment.md](time_alignment.md), the strength formula and the numbers on
the Live page in [metrics.md](metrics.md), compute measurements in
[multithreading_performance.md](multithreading_performance.md).

```text
UDP datagram -> queue (1024) -> one consumer task -> 8 s ring buffer per sensor
                                      |                   -> spectra (up to 10 Hz) -> WebSocket (10 Hz)
                                      +-> raw capture and sample rows while a run records
```

The live path shows what is happening now. It cannot be replayed, never reads
the history DB and never works out whether a run's analysis or report is ready.
The import contracts in `apps/server/pyproject.toml` enforce this: `ingest`,
`live` and `dsp` import nothing from `recording`, `history`, `analysis`,
`report` or `summary`.

## Limits and overflow

| Step | Limit | When it is exceeded |
|------|-------|---------------------|
| UDP queue | 1024 datagrams | The arriving datagram is dropped, counted for its sensor (`server_queue_drops`) and logged at most every 2 s |
| Ring buffer | 8 s per sensor (6400 samples at 800 Hz), never less than one FFT block | The oldest samples are overwritten; this is normal. Only a single chunk larger than the buffer counts as `buffer_overflow_drops` |
| Sensor's sample rate | 4096 Hz | Clamped, so a bad HELLO cannot grow the buffer |
| WebSocket send | 0.5 s per browser | That socket is closed; the browser reconnects |

The server acknowledges a DATA frame after taking it in. The sensor sends the
next one only then, so a slow server shows up as sensor queue
overflow, not as an endless backlog.

## Computing spectra

- One lock guards all buffers. It is held only to copy a block in or store a
  result; the FFT runs outside it, in a worker thread, so intake never waits
  for an FFT. Sensors are computed one after the other.
- Each tick takes the newest 2048 samples (2.56 s at 800 Hz) of every sensor
  with data in the last 2 s. There is no overlap-add bank: one block per tick.
- With up to 8 sensors the loop ticks at 10 Hz, or slower so that computing takes
  at most half the time. With more it pauses 0.25 s after every tick.
- A sensor without new samples keeps its last result. A result computed from a
  buffer that was flushed or replaced meanwhile is thrown away.
- The block is not filtered, only its mean is removed: the raw replay after Stop
  does the same, so a stored live row has the strength and noise floor the
  replay would compute.
- Samples of lost frames are missing values at their own time. They are filled
  with the mean of the others, which the FFT removes, and the rest is scaled by
  the window energy lost. A tone keeps its frequency and phase across the gap.
  Below 30 % of the window energy there is no spectrum: under that the peak
  scatters (`FFT_MIN_WINDOW_COVERAGE`).
- A tick computes the strength of the combined spectrum only. The dominant axis
  is worked out only for a stored row, which saves three quarters of the
  strength work when nothing records.

After a failed tick the loop retries with growing pauses, up to 5 s. 25 failures
in a row are one long back-off, and after three of those the loop gives up and
the task supervisor takes over
([run_lifecycle.md](run_lifecycle.md#services-and-shutdown)).

## Sending to the browsers

- One task builds the payload 10 times a second; 4 of those include the spectra.
  It is serialized once per distinct selected sensor, not per browser.
- A tick uses the connections and selections present when it starts.
- A failed tick costs one frame. Ten in a row restart the broadcaster and show
  up in `/api/health`.
- If the payload cannot be built, browsers get
  `{"error": "payload_build_failed"}`. The UI shows it as a server error, apart
  from a malformed payload, until the next valid one.
- The browser replaces its socket after a close (1.2 s, growing to 15 s), after
  10 s without a message (the server sends several a second, so silence is a
  dead link), and at once when the page becomes visible again and the socket is
  gone or was quiet for 3 s (a phone that slept keeps dead sockets).

## Diagnosing

`/api/health` has the counters. With default settings:

- `intake_stats.total_ingested_samples` grows by the sample rate times the
  number of sensors, per second.
- `intake_stats.last_compute_all_duration_s` (all sensors, one tick) stays well
  below 0.25 s.
- `ingest` shows queue depth, packet age and acknowledgement delay, overall and
  per sensor. A growing packet age means the server cannot keep up.
- Loss warnings look at the last 60 s only and the totals never reset, so an old
  loss does not keep health at `warn`. A sensor warns from 1 % of its frames
  lost. Loss that is expected (a sensor's first 5 s at this server, a Bluetooth
  scan or pairing) is counted apart and warns nowhere.
