# History DB Schema (v15)

The VibeSensor server stores run history, samples, analysis results and
application settings in a single SQLite file. Its location is the history DB
path setting in [configuration_reference.md](configuration_reference.md): by
default `data/history.db` next to the config file, and
`/var/lib/vibesensor/history.db` on the Pi.

## Design goals

| Goal | Approach |
|------|----------|
| Low overhead on Raspberry Pi 3A+ | WAL journal mode, batched inserts (256 rows), typed columns (no per-row JSON parsing) |
| Efficient long recordings | Keyset pagination (`id > ?`), streaming iterator, no full-run memory load; post-analysis selects rows from a light column pass and decodes only those |
| Queryable time-series | Typed columns for accel, speed, frequency, strength; indexed by `(run_id, t_s)` |

## Module organization

`history/` (`history_db.py` and its `*_store.py` helpers) is one synchronous repository over stdlib `sqlite3`:

- `history_db.py`: `HistoryDB`. Constructing it opens a writer connection and a
  `query_only` reader connection (WAL lets reads proceed during writes), each guarded by a
  `threading.Lock`, then enforces the schema and runs `PRAGMA quick_check`. It owns run
  creation/finalization, sample appends and keyset-paginated reads, analysis writes, delete
  and free-space pruning, and stale-recording recovery. `HistoryDB.settings_store()` hands
  the `settings_snapshot` table to `settings/settings_store.py` (`SettingsSnapshotStore`),
  which reads and writes it through this database's connections and locks.
  Async callers (route handlers, history use cases) offload calls with `asyncio.to_thread`.
- `db_schema.py`: schema DDL, `SCHEMA_VERSION`, open-time schema enforcement (any other
  version raises `IncompatibleHistoryDatabaseError`) and quick check.
- `db_quarantine.py`: `open_history_db`, the way the server opens the database. A file this
  version cannot open is moved to `history-db-backups/` and an empty database takes its place
  ("A database this version cannot open" below).
- `db_projection.py`: row-to-record projection for history list/detail reads.
- `sample_store.py`: row-serialization helpers for `samples_v2`. Reads decode a batch of rows
  a column at a time (msgspec decodes each row's `top_peaks` JSON straight into `StrengthPeak`);
  if any value in the batch is unusual (wrong type, non-finite, malformed peaks) the batch is
  decoded row by row instead, so results and corrupt-row warnings match the per-row path.
  The post-analysis reads the fields it analyses of its kept rows, without their peaks, straight
  into columns (`load_run_sample_columns` -> `SampleColumns`; a batch decoded a column at a time,
  with the same row-by-row fallback, which skips a row only where one of those fields is corrupt)
  and then the stored `top_peaks` of only the rows the raw replay does not rebuild, straight
  into columns (`load_run_peaks_by_id` -> `SamplePeaks`; the same peaks a full row decode
  keeps, with the same row-by-row fallback).
- `raw_capture_store.py`: file-backed raw waveform sidecars next to the DB file.

## Tables

### `runs`

One row per recording session.

| Column | Type | Description |
|--------|------|-------------|
| `run_id` | TEXT PK | UUID for the run |
| `case_id` | TEXT | Unused; always NULL. Kept so the schema needs no migration |
| `status` | TEXT | `recording` → `analyzing` → `complete` (or `error`). CHECK constraint enforces valid values. Transitions are enforced atomically via WHERE guards. |
| `start_time_utc` | TEXT | ISO-8601 start time |
| `end_time_utc` | TEXT | ISO-8601 end time (set on finalize; storing an analysis or analysis error fills it only when finalize never set it) |
| `metadata_json` | TEXT | Run-level metadata (car config, language, sensor model, etc.) |
| `car_name` | TEXT | Denormalized active car name used by the history list path |
| `raw_capture_manifest_json` | TEXT | Raw waveform sidecar manifest; may remain after raw files are pruned so history can report missing raw capture explicitly |
| `analysis_json` | TEXT | Post-run analysis summary (`AnalysisSummary` in `summary/contracts.py`) |
| `error_message` | TEXT | Error description when status = `error` |
| `sample_count` | INTEGER | Running count of appended `samples_v2` rows (analysis windows, not raw accelerometer samples; the raw count is the manifest's `total_samples`) |
| `created_at` | TEXT | Row creation timestamp |
| `analysis_started_at` | TEXT | When analysis started |
| `analysis_completed_at` | TEXT | When analysis finished |

### `samples_v2`

One row per sensor frame — **no JSON blobs**. All `SensorFrame` scalar fields
are stored as typed columns; peak arrays use compact JSON in a TEXT column and
are rehydrated back into typed `SensorFrame.top_peaks` data on read (the post-run
analysis reads them as `SamplePeaks` columns instead).

The `client_id` and `client_name` columns are the stored names of `SensorFrame.sensor_id`
and `sensor_name`: the schema has no migrations, so `history/sample_store.py` maps the
names when it reads and writes a row. The same goes for the `client_names` table below.

| Column | Type | Description |
|--------|------|-------------|
| `id` | INTEGER PK | Auto-increment row ID |
| `run_id` | TEXT FK | References `runs(run_id)` with `ON DELETE CASCADE` |
| `timestamp_utc` | TEXT | ISO-8601 sample time |
| `t_s` | REAL | Seconds since run start (monotonic) |
| `analysis_window_start_us` | INTEGER | Optional start of the row's FFT block in run-monotonic microseconds (never negative for a synced window) |
| `analysis_window_end_us` | INTEGER | Optional raw-analysis window end timestamp in run-monotonic microseconds |
| `analysis_window_synced` | INTEGER | Optional boolean flag (`0`/`1`) indicating whether the analysis window is synchronized to raw capture timing |
| `client_id` | TEXT | Sensor MAC address (hex) |
| `client_name` | TEXT | Human-readable sensor name |
| `location` | TEXT | Mounting position (e.g. `front_left`) |
| `sample_rate_hz` | INTEGER | Raw ADC sample rate |
| `speed_kmh` | REAL | Effective vehicle speed |
| `gps_speed_kmh` | REAL | GPS-derived speed |
| `speed_source` | TEXT | `gps`, `obd2`, `manual`, `fallback_manual`, `none`, or `gps_unaligned` / `obd2_unaligned` (live source chosen, no speed for this row) |
| `engine_rpm` | REAL | Engine RPM |
| `engine_rpm_source` | TEXT | Source of RPM data |
| `gear` | REAL | Current gear |
| `final_drive_ratio` | REAL | Final drive ratio |
| `accel_x_g` | REAL | X-axis acceleration (g) |
| `accel_y_g` | REAL | Y-axis acceleration (g) |
| `accel_z_g` | REAL | Z-axis acceleration (g) |
| `dominant_freq_hz` | REAL | Dominant vibration frequency |
| `dominant_axis` | TEXT | Real dominant axis (`x`/`y`/`z`) when one axis clearly owns the strongest peak, `combined` when the strongest peak is non-directional across axes, empty when unavailable |
| `vibration_strength_db` | REAL | Vibration strength in dB |
| `strength_bucket` | TEXT | Strength classification label |
| `strength_peak_amp_g` | REAL | Peak amplitude (g) |
| `strength_floor_amp_g` | REAL | Noise floor amplitude (g) |
| `frames_dropped_total` | INTEGER | Cumulative dropped frames |
| `queue_overflow_drops` | INTEGER | Cumulative sensor queue-overflow drops, without expected (server restart, Bluetooth scan) drops |
| `top_peaks` | TEXT | JSON array of combined top peaks |

**Indexes:**
- `idx_samples_v2_run_id` on `(run_id)` — fast lookup by run
- `idx_samples_v2_run_time` on `(run_id, t_s)` — time-range queries

### `unfinished_analyses`

Post-analysis attempts not yet finished, one row per run being analysed.

| Column | Type | Description |
|--------|------|-------------|
| `run_id` | TEXT PK | References `runs(run_id)` with `ON DELETE CASCADE` |
| `boot_id` | TEXT | Boot id of the latest attempt's start (`NULL` off Linux) |
| `crash_count` | INTEGER | Attempts that ended with the server process dying in the boot they started in |

`begin_analysis_attempt(run_id, boot_id=...)` (only while the run is
`analyzing`) runs before the worker starts: a row left from the same boot means
the previous attempt crashed the server, so `crash_count` goes up; a row from
another boot (power lost) leaves it unchanged. `store_analysis()` and
`store_analysis_error()` delete the row. A `crash_count` of 2 means the worker
stores the run as `error` instead of trying again (see
`docs/run_lifecycle.md`). The table is created with `CREATE TABLE IF NOT
EXISTS` on every open, so a current-version (v15) database gains it without a
version bump; the same open drops its predecessor `analysis_attempts`, which
counted power cuts as crashes.

### `settings_snapshot`

Single-row table for persistent application settings.

| Column | Type | Description |
|--------|------|-------------|
| `id` | INTEGER PK | Always 1 (CHECK constraint) |
| `value_json` | TEXT | JSON-encoded settings snapshot |
| `updated_at` | TEXT | Last update timestamp |

`value_json` is decoded by `SettingsSnapshotRecord` in
`settings/snapshot_codec.py` (msgspec, defaults for missing top-level keys).
Each entry in `cars` is a `CarConfigPayload` (`settings/car_config.py`): the
same shape is served by `GET /api/settings/cars`, and it carries the car's
`aspects` (`AnalysisSettingsPayload`) and optional `order_reference_status`.

### `client_names`

Unused. Older versions kept sensor display names here. A sensor's assigned
name and location now live only in the `settings_snapshot` payload
(`sensorsByMac`), and no code reads or writes this table. It stays in the
schema so existing databases open without a migration.

| Column | Type | Description |
|--------|------|-------------|
| `client_id` | TEXT PK | Sensor MAC (hex) |
| `name` | TEXT | Legacy display name |
| `updated_at` | TEXT | Last update timestamp |

## Schema version policy

Schema versioning uses SQLite's `PRAGMA user_version`. The current schema is the
only supported runtime schema. On startup `HistoryDB` checks
the stored integer version:

| Stored version | `HistoryDB` |
|----------------|--------|
| `0` on a fresh DB with no user tables | Creates all tables, stamps `user_version = 15` |
| `0` with a legacy `schema_meta` table present | Raises `IncompatibleHistoryDatabaseError` (`legacy-schema-meta`) |
| `0` with unexpected user tables | Raises `IncompatibleHistoryDatabaseError` (`unexpected-user-tables`) |
| `15` | No action needed beyond ensuring current tables/indexes exist |
| Any older value, including `11`-`14` | Raises `IncompatibleHistoryDatabaseError` (`unsupported-schema`) |
| Newer than `15` | Raises `IncompatibleHistoryDatabaseError` (`newer-schema`; downgrade not supported) |

There are no in-place migrations from older history DB versions, and `HistoryDB`
itself never changes a file it rejects.

### A database this version cannot open

The server opens the database through `open_history_db`
(`history/db_quarantine.py`). When the file is rejected as above, is not a
SQLite database at all, or is malformed beyond opening (`SQLITE_NOTADB`,
`SQLITE_CORRUPT`; a power cut on a worn SD card can do this), the server would
otherwise fail every start and be restarted by systemd forever. Instead it:

1. moves `history.db`, its `-wal`/`-shm` files and the `raw-runs/` directory
   into a new directory `history-db-backups/<stem>.<reason>-<UTC time>/` next
   to the database. `<reason>` is `unreadable` or the code above with the
   stored version, e.g. `newer-schema-v16`. A move costs no disk space;
2. keeps only the newest two entries of `history-db-backups/` and deletes
   older ones, so repeating this can never fill the disk;
3. creates an empty current-schema database and starts. Runs, car and sensor
   settings start empty;
4. logs both steps at `CRITICAL`, lists the entries of `history-db-backups/` in
   `/api/health` as `history_db_quarantined`, and marks the `database`
   subsystem `degraded` (`history_db_quarantined`) for as long as an entry
   exists. The overall `status` is not affected: the updater's boot check
   must not revert an update over a history the previous version cannot use
   either.

Other failures (no permission, a full or read-only disk, a locked file) are
not a reason to set the database aside: they are raised and the start fails.
A database that opens but fails `PRAGMA quick_check` is not moved either; it
stays readable with writes disabled (`db_corruption_detected`). The server
still starts on it: startup re-queues and re-analyses nothing there (neither a
re-queue nor a result can be stored), and every new write is refused, raw
capture files under `raw-runs/` included (a recording there stores nothing).
The update boot check reverts an update over this only when the corruption
appeared with the new version. To repair or replace such a database see "The
history DB is corrupt (`db_corruption_detected`)" in
[operational-runbooks.md](operational-runbooks.md).

To restore a quarantined database see "Diagnose storage or history DB write
problems" in [operational-runbooks.md](operational-runbooks.md).

## Performance settings

| Setting | Value | Rationale |
|---------|-------|-----------|
| `journal_mode` | WAL | Allows concurrent reads during writes |
| `wal_autocheckpoint` | 500 | Prevents unbounded WAL growth |
| `foreign_keys` | ON | Cascade deletes for samples when a run is deleted |
| `busy_timeout` | 5000 ms | Waits out short lock contention instead of failing |
| `query_only` | ON (reader connection) | The reader connection can never write |
| `mmap_size` | 256 MiB (reader connection) | Reads pages straight from the mapped file instead of copying them into SQLite's cache; the post-analysis sample loads fetch 10-20% faster on the Pi. Mapped pages show up as file-backed RSS but are ordinary reclaimable page cache |
| Batch insert size | 256 | Balances transaction overhead vs. memory usage |
| Read batch size | 1000 (default) | Keyset pagination for streaming reads |

## Run export

`GET /api/history/{run_id}/export` (History → Export) returns one ZIP:

| Entry | Contents |
|-------|----------|
| `<run>.json` | Run metadata and the stored analysis |
| `<run>_analysis_windows.csv` | One row per `samples_v2` row: the per-window summaries (speed, peaks, strength) the analysis used, not raw samples |
| `raw-capture/manifest.json` | Raw capture manifest (sensors, sample rates, sample counts, clock sync, losses) |
| `raw-capture/<sensor>.raw.i16le` | Raw accelerometer samples, interleaved little-endian int16 x/y/z |
| `raw-capture/<sensor>.index.jsonl` | One line per received chunk: `sample_start`, `sample_count`, first-sample time `t0_us`, `byte_offset` into the `.raw.i16le` file |

The `raw-capture/` entries are left out when the run kept no raw capture (or its
files were pruned). A 10-minute single-sensor run adds about 3 MB before
compression. Export spools that outgrow memory are written next to the database,
not to the Pi's RAM-backed `/tmp`.

## Startup retention policy

On startup, the container opens `HistoryDB`, first recovers runs left
`recording` by a power cut (see "Cut off before Stop" in
`docs/run_lifecycle.md`), then keeps every run, however old, while the disk
holding the database has at least `RUN_HISTORY_MIN_FREE_BYTES` (1 GiB, in
`apps/server/vibesensor/app/composition.py`) free. Below that,
`HistoryDB.prune_oldest_runs_for_free_space` deletes the oldest `complete` or
`error` run (in recording order, `rowid`, so a run stamped on a wrong clock is
not mistaken for old or new) with its raw capture, one at a time, until enough
is free. The database's free pages (`PRAGMA freelist_count`) count as free: the
file does not shrink, but the next runs reuse them. `recording` and `analyzing`
runs are never deleted automatically. The journal logs `Disk below 1024 MiB
free: deleted the N oldest finished run(s): …`.

The 1 GiB floor leaves room for an update's 600 MB download and many drives (a
10-minute single-sensor run is about 3 MB of raw capture plus its sample rows).
Run deletion removes sample rows through the `ON DELETE CASCADE` foreign key on
`samples_v2`, plus the raw-capture sidecar directory.

## Outdated stored analyses

`runs.analysis_json` carries `_schema_version`
(`PERSISTED_ANALYSIS_SCHEMA_VERSION` in `summary/persisted_analysis.py`). When
the summary contract gains a required field or drops one (the top-level
summary forbids unknown keys), or a stored value changes meaning (the
diagnosis's mg scale, its `db_above_floor` floor, `unexplained_vibration` going
from a flag to where and how strong), the version is bumped. On startup,
`HistoryDB.requeue_outdated_analyses()` moves every `complete` run whose stored
analysis cannot be used (another version, or damaged: not valid JSON or not an
object) back to `analyzing` with its analysis cleared, and the startup re-queue
of every `analyzing` run (all of them, however many) re-analyses them from
their stored samples (and raw capture, when still present). Readers treat an
analysis with any other version as unsupported. Because startup leaves no
unusable analysis behind, `list_runs()` reads only whether a run has one
(`typeof(analysis_json)`), never the analysis itself, and lists every run.
Checking each analysis parses all of it on every list (60 runs with 3 MB
analyses: 136 ms on a development machine, against 0.3 ms for `typeof`). The exception is a write-disabled database, where startup re-queues
nothing: there `list_runs()` checks each analysis with the same predicate and
marks an unusable one `analysis_corrupt`, as opening the run does.

A database created by an older version may still have an unused nullable
`runs.whole_run_artifact_manifest_json` column. Nothing reads or writes it.
