"""History DB schema plus open-time schema enforcement and rejection of other versions."""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path

LOGGER = logging.getLogger(__name__)

__all__ = [
    "SCHEMA_SQL",
    "SCHEMA_VERSION",
    "IncompatibleHistoryDatabaseError",
    "ensure_schema",
    "quick_check_problems",
]


SCHEMA_VERSION = 15

SCHEMA_SQL = """\
CREATE TABLE IF NOT EXISTS runs (
    run_id                  TEXT PRIMARY KEY,
    case_id                 TEXT,
    status                  TEXT NOT NULL DEFAULT 'recording'
                            CHECK (status IN ('recording', 'analyzing', 'complete', 'error')),
    start_time_utc          TEXT NOT NULL,
    end_time_utc            TEXT,
    metadata_json           TEXT NOT NULL,
    car_name                TEXT,
    raw_capture_manifest_json TEXT,
    analysis_json           TEXT,
    error_message           TEXT,
    sample_count            INTEGER NOT NULL DEFAULT 0,
    created_at              TEXT NOT NULL,
    analysis_started_at     TEXT,
    analysis_completed_at   TEXT
);

CREATE TABLE IF NOT EXISTS samples_v2 (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id                TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
    timestamp_utc         TEXT,
    t_s                   REAL,
    analysis_window_start_us INTEGER,
    analysis_window_end_us INTEGER,
    analysis_window_synced INTEGER,
    client_id             TEXT,
    client_name           TEXT,
    location              TEXT,
    sample_rate_hz        INTEGER,
    speed_kmh             REAL,
    gps_speed_kmh         REAL,
    speed_source          TEXT,
    engine_rpm            REAL,
    engine_rpm_source     TEXT,
    gear                  REAL,
    final_drive_ratio     REAL,
    accel_x_g             REAL,
    accel_y_g             REAL,
    accel_z_g             REAL,
    dominant_freq_hz      REAL,
    dominant_axis         TEXT,
    vibration_strength_db REAL,
    strength_bucket       TEXT,
    strength_peak_amp_g   REAL,
    strength_floor_amp_g  REAL,
    frames_dropped_total  INTEGER DEFAULT 0,
    queue_overflow_drops  INTEGER DEFAULT 0,
    top_peaks             TEXT
);

CREATE INDEX IF NOT EXISTS idx_samples_v2_run_id ON samples_v2(run_id);
CREATE INDEX IF NOT EXISTS idx_samples_v2_run_time ON samples_v2(run_id, t_s);

-- The post-analysis in flight for an analyzing run: the boot it started in, and
-- how many earlier attempts died in the boot they started in (the server crashed,
-- most likely out of memory), so such a run is failed instead of retried forever.
-- An attempt a reboot or power cut ended does not count.
CREATE TABLE IF NOT EXISTS unfinished_analyses (
    run_id          TEXT PRIMARY KEY REFERENCES runs(run_id) ON DELETE CASCADE,
    boot_id         TEXT,
    crash_count     INTEGER NOT NULL DEFAULT 0
);
-- Its predecessor counted every unfinished attempt, power cuts included.
DROP TABLE IF EXISTS analysis_attempts;

CREATE INDEX IF NOT EXISTS idx_runs_status ON runs(status);
CREATE INDEX IF NOT EXISTS idx_runs_created_at ON runs(created_at);
CREATE INDEX IF NOT EXISTS idx_runs_status_created_at ON runs(status, created_at);

CREATE TABLE IF NOT EXISTS settings_snapshot (
    id          INTEGER PRIMARY KEY CHECK(id = 1),
    value_json  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS client_names (
    client_id   TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
"""


_USER_TABLES_SQL = """
SELECT name FROM sqlite_master
WHERE type = 'table' AND name NOT LIKE 'sqlite_%'
"""


class IncompatibleHistoryDatabaseError(RuntimeError):
    """The file is a database, but not one of the current schema version.

    ``reason`` is a short stable code (``newer-schema``, ``unsupported-schema``,
    ``legacy-schema-meta``, ``unexpected-user-tables``).
    """

    def __init__(self, message: str, *, version: int, reason: str) -> None:
        super().__init__(message)
        self.version = version
        self.reason = reason


def ensure_schema(conn: sqlite3.Connection, db_path: Path) -> None:
    """Create or re-apply the current schema; reject anything else.

    Runs on the freshly opened writer connection before any other access.
    There are no migrations: any other version raises
    ``IncompatibleHistoryDatabaseError`` and leaves the file untouched.
    """
    row = conn.execute("PRAGMA user_version").fetchone()
    version = int(row[0]) if row is not None else 0
    if version == 0:
        user_tables = {str(name) for (name,) in conn.execute(_USER_TABLES_SQL).fetchall()}
        if "schema_meta" in user_tables:
            raise IncompatibleHistoryDatabaseError(
                version=version,
                reason="legacy-schema-meta",
                message=(
                    f"Database at {db_path} uses a legacy schema_meta table "
                    f"incompatible with the current v{SCHEMA_VERSION} format."
                ),
            )
        if user_tables:
            raise IncompatibleHistoryDatabaseError(
                version=version,
                reason="unexpected-user-tables",
                message=(
                    f"Database at {db_path} has user tables but no schema version and is "
                    f"incompatible with the current v{SCHEMA_VERSION} format."
                ),
            )
        _apply_schema(conn, set_version=True)
        return
    if version == SCHEMA_VERSION:
        _apply_schema(conn, set_version=False)
        return
    if version > SCHEMA_VERSION:
        raise IncompatibleHistoryDatabaseError(
            version=version,
            reason="newer-schema",
            message=(
                f"History DB schema version {version} is newer than supported {SCHEMA_VERSION}."
            ),
        )
    raise IncompatibleHistoryDatabaseError(
        version=version,
        reason="unsupported-schema",
        message=f"Database schema v{version} is incompatible with current v{SCHEMA_VERSION}.",
    )


def _apply_schema(conn: sqlite3.Connection, *, set_version: bool) -> None:
    """Run ``SCHEMA_SQL`` (and stamp the version) as one transaction.

    ``executescript`` would otherwise run each statement in autocommit: a power
    cut after the tables but before ``user_version`` left a file every later
    start rejects as ``unexpected-user-tables``.
    """
    version_sql = f"PRAGMA user_version = {SCHEMA_VERSION};\n" if set_version else ""
    try:
        conn.executescript(f"BEGIN IMMEDIATE;\n{SCHEMA_SQL}{version_sql}COMMIT;\n")
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise


def quick_check_problems(conn: sqlite3.Connection) -> list[str]:
    """Return ``PRAGMA quick_check`` findings other than ``ok``."""
    return [
        str(row[0]) for row in conn.execute("PRAGMA quick_check").fetchall() if str(row[0]) != "ok"
    ]
