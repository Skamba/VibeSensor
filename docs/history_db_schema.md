# History database

One SQLite file holds runs, their stored analyses and the app's settings. Raw
accelerometer samples are files in `raw-runs/` next to it. The path is
`storage.history_db_path` in the config
([configuration_reference.md](configuration_reference.md)): `data/history.db`
next to the config file by default, `/var/lib/vibesensor/history.db` on the Pi.

The DDL is in `apps/server/vibesensor/history/db_schema.py`. This page explains
what it does not say.

## Tables

### `runs`

One row per recording.

| Column | Note |
|--------|------|
| `status` | `recording` -> `analyzing` -> `complete` or `error` ([run_lifecycle.md](run_lifecycle.md)) |
| `car_name` | Copy of the name in the metadata, so the list need not parse it |
| `sample_count` | Rows in `samples_v2`, not raw samples; those are `total_samples` in the raw manifest |
| `raw_capture_manifest_json` | Stays when the raw files are gone, so History can say they are missing |
| `analysis_json` | The stored analysis (`summary/contracts.py`) |
| `case_id` | Unused, always NULL |

A database made by an older version may also have the unused column
`whole_run_artifact_manifest_json`.

### `samples_v2`

One row per sensor per recorder tick (4 a second): a summary of the sensor's
last FFT block, not raw samples. Values are plain columns, so queries parse no
JSON.

| Column | Note |
|--------|------|
| `client_id`, `client_name` | The sensor's MAC and name; the code calls them `sensor_id` and `sensor_name` |
| `t_s` | Seconds since run start, monotonic |
| `analysis_window_start_us`, `analysis_window_end_us` | The FFT block in microseconds since run start |
| `analysis_window_synced` | 1 when those come from the sensor's synced clock ([time_alignment.md](time_alignment.md)) |
| `speed_source` | `gps`, `obd2`, `manual`, `fallback_manual`, `none`; `gps_unaligned` or `obd2_unaligned` when the live source had no reading for this row |
| `dominant_axis` | `x`, `y` or `z` when one axis clearly owns the strongest peak, `combined` when none does, empty when unknown |
| `frames_dropped_total`, `queue_overflow_drops` | Running totals of the sensor; the second leaves out expected losses (server restart, Bluetooth scan) |
| `top_peaks` | JSON: up to 8 ranked peaks of the combined spectrum ([metrics.md](metrics.md#stored-metric-fields)) |

A cell of another type than its column's is converted. A row with a value that
cannot be is skipped and logged.

### `unfinished_analyses`

One row per run being analysed, written before the work starts and deleted with
its result: the boot of the latest attempt, and how many attempts ended with the
server dying in the boot they started in. After two, the run is stored as
`error` ([run_lifecycle.md](run_lifecycle.md#analysis-queue)).

### `settings_snapshot`

One row of JSON with cars, sensor names and locations, speed source and display
preferences. A key an older version did not have takes its default. If the row
cannot be decoded, a warning is logged and the app runs on default settings.

### `client_names`

Unused. Sensor names are in `settings_snapshot`.

## Schema version

`PRAGMA user_version` holds the schema version, now 15. **There are no
migrations**: any other version, older or newer, and any file with unexpected
tables is refused and left unchanged. That is why unused columns and old names
stay: removing them would cost the user the history. A new table can be added
without a new version, because missing tables are created at every open.

### A database this version cannot open

A refused, malformed or non-SQLite file (a power cut on a worn SD card can cause
that) would otherwise make every start fail, and systemd would restart the
server forever. So the server:

1. moves the database, its `-wal` and `-shm` files and `raw-runs/` to
   `history-db-backups/<name>.<reason>-<UTC time>/` next to it. A move needs no
   disk space;
2. keeps the newest two of those backups, so repeats cannot fill the disk;
3. starts with an empty database. Runs, cars and sensor settings start empty;
4. logs this at `CRITICAL` and lists the backups in `/api/health` as
   `history_db_quarantined` for as long as one exists. Only the `database`
   subsystem becomes `degraded`, not the overall status: otherwise the updater
   would revert to a version that cannot use that history either.

A missing permission, a full or read-only disk or a locked file is no reason to
set the database aside. The start fails with that error.

A database that opens but fails `PRAGMA quick_check` stays where it is, readable
but with every write refused (`db_corruption_detected`). Nothing is re-analysed,
and a new recording stores nothing, raw files included. The updater reverts an
update over this only when the corruption appeared with the new version.

To repair or restore a database, see "The history DB is corrupt
(`db_corruption_detected`)" and "Diagnose storage or history DB write problems"
in [operational-runbooks.md](operational-runbooks.md).

## Access

- One writer connection and one read-only connection, each with its own lock.
  In WAL mode, reads go on during writes. The database code is synchronous;
  async callers run it in a thread.
- `foreign_keys` is on: deleting a run deletes its rows. The raw files are
  deleted with it.
- `wal_autocheckpoint` 500 keeps the WAL file small; `busy_timeout` 5 s waits out
  a short lock.
- The reader maps up to 256 MiB of the file, which loads the rows for an analysis
  10-20% faster on the Pi. The mapped pages count as resident memory but are
  page cache the system can take back.
- Rows are inserted 256 at a time and read in pages by `id`, never a whole run
  at once.
- The run list looks only at whether an analysis exists (`typeof`), never at its
  text. Parsing 60 analyses of 3 MB each took 136 ms on a development machine;
  this takes 0.3 ms.

## Disk space

At startup every run is kept, however old, while the disk has 1 GiB free. That
leaves room for a 600 MB update download and many drives (a 10-minute run with
one sensor is about 3 MB of raw files plus its rows).

Below 1 GiB, the oldest finished runs are deleted with their raw files, one at a
time, until enough is free. The journal logs `Disk below 1024 MiB free: deleted
the N oldest finished run(s)`. "Oldest" is recording order, not the date, which
can be wrong on the Pi. Free pages inside the database count as free space, since
the file does not shrink but later runs reuse them. Runs still `recording` or
`analyzing` are never deleted.

## Outdated analyses

A stored analysis carries `_schema_version`
(`PERSISTED_ANALYSIS_SCHEMA_VERSION` in `summary/persisted_analysis.py`). Raise
it when the summary gains a required field, drops one, or a stored value changes
meaning. At the next start every finished run with another version, or with a
damaged analysis, is analysed again from its stored rows and raw files.

A write-disabled database cannot do that. There the list checks every analysis
and marks an unusable one `analysis_corrupt`.

## Export

`GET /api/history/{run_id}/export` (Export in History) returns a ZIP:

| Entry | Contents |
|-------|----------|
| `<run>.json` | Run metadata and the stored analysis |
| `<run>_analysis_windows.csv` | The `samples_v2` rows (sensor columns are `sensor_id` and `sensor_name`), not raw samples |
| `raw-capture/manifest.json` | Sensors, sample rates and counts, clock sync, losses |
| `raw-capture/<sensor>.raw.i16le` | Raw samples: interleaved little-endian int16 x, y, z |
| `raw-capture/<sensor>.index.jsonl` | One line per received chunk: `sample_start`, `sample_count`, `t0_us` (time of its first sample) and `byte_offset` in the `.raw.i16le` file |

Without raw files the `raw-capture/` entries are left out. A large export is
buffered next to the database, not in the Pi's RAM-backed `/tmp`.
