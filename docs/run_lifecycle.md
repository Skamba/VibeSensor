# Run lifecycle

What happens to a run from Start to its stored analysis, and what is kept when
something fails. Where the data is stored is in
[history_db_schema.md](history_db_schema.md); what the analysis does is in
[analysis_pipeline.md](analysis_pipeline.md).

```text
idle -> recording -> flush and finalize -> queued -> analyzing -> complete or error
```

At most one run records at a time. Pressing Start while one records stops and
queues that run first. Analysis starts only after Stop and runs outside the
recording loop.

## Before Start: capture readiness

`/api/recording/status` carries the checklist the Live page shows. The backend
decides; the UI only words the reasons.

| Check | Blocks Start when | Only warns when |
|-------|-------------------|-----------------|
| `sensors_ready` | No live sensor, a sensor without a location, over 2 % of frames lost in the last 10 s, or a sensor whose [timing check](time_alignment.md#sensor-timing-check) failed | Less loss than that, or few sensors |
| `reference_ready` | No active car; no speed from the chosen source, or one older than 2 s; the typed-in fallback standing in for a live source; OBD-II without RPM from the last 1 s (not for an EV) | - |
| `speed_stable` | Never | 20 km/h or more was not held steady for 8 s; advice for the guided hold step |

A live 0 km/h is a valid speed, so a run can start while parked. Missing car
references never block: the run still records, it just tests less.

`capabilities` says what the run can test, by the same rule as the source checks
after the run and the car pages. It is `null` without an active car.

| Family | Values |
|--------|--------|
| `wheel` | `ok`, `missing_tire` |
| `driveline` | `ok`, `estimated_final_drive` (a weak library value), `missing_final_drive`, `missing_tire` |
| `engine` | `measured` (fresh OBD-II RPM), `estimated_top_gear` (from speed and ratios), `estimated_ratios` (a ratio is a weak library value), `missing_tire`, `missing_final_drive`, `missing_top_gear`, `missing_ratios` (both), `not_applicable` (EV), `hybrid_estimated` (plug-in hybrid: the engine may be off) |

With a typed-in speed, a family that has its references is `manual_speed`: it
holds only at that speed.

## Recording active

- Start clears the live sensor buffers and takes a snapshot of the car, sensors
  and settings.
- Four times a second the recorder stores one row per sensor with recent data.
  Ticks keep a fixed schedule on the monotonic clock; after an overrun of more
  than one interval the schedule restarts at now, without a burst.
- Raw samples go to files next to the database at the same time, once their
  sensor is synced ([time_alignment.md](time_alignment.md#raw-capture)). Chunks
  that arrive before the HELLO that names the sample rate (after a server
  restart) are held, up to 20 per sensor.
- A run stops by itself with `no_data_timeout` after 60 s without new frames.
  That is long enough for a sensor to reconnect (15 s connect timeout, retries
  at most 10 s apart). Status reports `no_data_s`, so the Live page can warn
  first.
- It stops with `max_duration` after 30 minutes, which keeps the analysis within
  the Pi's memory. Status keeps `last_stop_reason` until the next Start.
- The Live timer counts on from `elapsed_s` (monotonic), never from the start
  time, which is wrong while the Pi's clock is unset.
- Undervoltage, or a chip temperature of 80 °C or more, during the run is stored
  in its metadata and becomes a warning in the report and in History.

### Guided test drive

The Live page posts each step (`sweep`, `hold`, `coast_down`, `brake`, or `null`
at the end) to `POST /api/recording/guided-phase`. Steps are stored in run time,
the same clock as the rows' `t_s`. Status returns the open step and the finished
ones, so a reloaded page picks up where it was.

During `brake` the server counts firm stops by the analysis's own rule
([Braking](analysis_pipeline.md#braking)). A stop counts about 4 s after it
ends, once later readings can no longer change it.

### The Pi's clock

The Pi has no clock battery, so it can start a run at the wrong time. The clock
is trusted once NTP has set it or a browser has confirmed it.

- The browser sends its time before Start, which steps a wrong clock, and again
  after Stop. VibeSensor never steps the clock during a recording, but NTP can: a
  run's end is its start plus elapsed time, so its duration stays right.
- A run started on an untrusted clock is marked `start_time_unverified` and
  keeps its start on the monotonic clock plus the boot id.
- Once the clock is trusted, runs of the same boot get their right times. This
  is tried at startup, after a browser report, after each analysis, and when NTP
  sets the clock with no browser open. Exports re-time their rows too. After a
  reboot it is no longer possible and the mark stays.

## Stop and finalize

1. Store the last pending rows.
2. Close the raw capture and store its manifest.
3. Store the run's end and metadata in history, creating its row first if no
   sample ever did.
4. Queue the analysis, if both the raw capture and the history row are settled.

Each step's result is stored in the run metadata, where the report reads why
something is missing. A run without samples is queued too and ends with the
error "No samples collected during run", so no run vanishes.

The Live page names the stopped run with `raw_samples_written`, the raw samples
of all sensors together. That is the "Raw samples" number in History;
`samples_written` counts stored rows.

When a step fails:

| Failure | What happens |
|---------|--------------|
| Raw capture not closed within 5 s (slow disk) | The run is finalized but not analysed yet. The writer goes on, and the analysis is queued when it reports back. If the server dies first, the next start queues it |
| History finalize fails (full disk) | The run stays `recording` and the next start recovers it as below. Analysing it now would store a result without its end time |
| Raw chunk only partly written (full disk) | It is cut off again from the data file and the index, so later chunks still line up |

### Storage retries

- Creating the run's history row: after 5 failures there is a pause of 2 s,
  growing to 10 s. Rows that arrive without a history row are dropped and
  counted, not queued.
- Storing rows: 3 attempts (0.1 and 0.3 s apart), then they are dropped and
  counted.
- On a database that failed its startup check, Start still works but nothing is
  stored, raw capture included, because files without a run could never be found
  or deleted. `/api/health` reports `db_corruption_detected` and
  `persistence_write_error`.

## Cut off before Stop

The Pi runs from the car, so power can go at any moment. Rows are committed as
they are written, raw files are written unbuffered, and every 5 s they are synced
to disk with a checkpoint (run start and clock proofs). A power cut loses at
most the last few seconds.

At the next start every run still `recording` is recovered:

- Without stored rows it becomes `error`: "Recording was cut off before Stop …
  before any data was saved."
- Otherwise it ends at its last row, is marked `interrupted`, gets its raw
  capture back from the files (whole chunks only) and is analysed like any other
  run. The report and History say the recording was cut off.

## Analysis queue

Runs are analysed one at a time, oldest first, on a background thread.

- A database, file or memory error is retried after 0.5, 1 and 2 s.
- Any other error is stored as that run's error, and the next run goes on.
- Each attempt is recorded with the boot id before it starts. If the server died
  during an attempt in the same boot, that counts as a crash; a reboot or power
  cut does not. After 2 crashes the run becomes `error` ("Analysis did not
  finish in 2 attempts … Record a shorter run."). Without this, a run too big
  for the Pi's memory would crash the server at every start.
- To bound memory, at most 12,000 rows are analysed: evenly spaced ticks with
  all sensors, plus the loudest row of each stretch. The raw files are mapped,
  not copied.
- Raw files that hold no whole samples are ignored and the stored rows are used.

## Readiness for the UI and the report

History and the report read one derived `lifecycle` object
(`history/run_lifecycle.py`) and do not work out readiness themselves. Two
points are easy to misread:

- A stored run is never `running`: the database does not record when work on it
  starts, so a queued run and the one being analysed both read `pending`.
- `raw_capture: missing` means the manifest is there but the files are gone.
  `not_recorded` means there never were any.

## Services and shutdown

- A background service that fails or returns is restarted after 1 s, doubling to
  60 s. While it waits, `/api/health` lists it in `background_task_failures`.
  After 60 s of running well the delay starts again at 1 s.
- Three are critical: sensor intake, the processing loop and the recorder. When
  one fails again after three restarts, the server exits and systemd starts a
  fresh one. The others (live view, speed sources, clock and power watch) are
  retried for as long as the server runs.
- A watchdog thread ends the server when the event loop or the processing loop
  stands still for 120 s, after writing every thread's stack to the journal.
- Shutdown closes the sensor sockets, cancels the services (up to 3 s) and a
  running update or flash (3 s), stops the recording and waits up to 10 s for
  the analysis. That is 18 s in all, within the 20 s after which systemd kills
  the server. An analysis cut off here runs again at the next start.
