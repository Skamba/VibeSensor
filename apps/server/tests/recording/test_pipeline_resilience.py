"""Recording pipeline error visibility: worker outcomes, queue warnings, status/health.

Retry, cooldown and drop accounting live in ``test_persistence_writer.py``.
"""

from __future__ import annotations

import logging
import threading
import time

import pytest

from vibesensor.analysis.post_analysis import _WARN_QUEUE_DEPTH, PostAnalysisWorker
from vibesensor.recording.run_metadata import run_metadata_from_mapping
from vibesensor.recording.run_schema import RunMetadata

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _run_metadata(run_id: str, *, language: str = "en") -> RunMetadata:
    return run_metadata_from_mapping(
        {
            "run_id": run_id,
            "start_time_utc": "2025-01-01T00:00:00Z",
            "sensor_model": "fixture-sensor",
            "raw_sample_rate_hz": 800,
            "sample_rate_hz": 800,
            "feature_interval_s": 1.0,
            "language": language,
        }
    )


# ---------------------------------------------------------------------------
# Persistence coordination drop tracking
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Retry cooldown
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# PostAnalysisWorker — last completed outcome tracking
# ---------------------------------------------------------------------------


class TestPostAnalysisOutcomeTracking:
    def test_outcome_after_no_metadata(self, history_db) -> None:
        """A run missing from history records a metadata error outcome."""
        worker = PostAnalysisWorker(history_db=history_db)
        worker.schedule("run-nometa")
        assert worker.wait(timeout_s=10.0)

        snapshot = worker.snapshot()
        assert snapshot.last_completed_run_id == "run-nometa"
        assert snapshot.last_completed_error is not None
        assert "Metadata" in snapshot.last_completed_error

    def test_outcome_after_no_samples(self, history_db) -> None:
        """A stored run without samples records a samples error outcome."""
        history_db.create_run("run-empty", "2025-01-01T00:00:00Z", _run_metadata("run-empty"))
        worker = PostAnalysisWorker(history_db=history_db)
        worker.schedule("run-empty")
        assert worker.wait(timeout_s=10.0)

        snapshot = worker.snapshot()
        assert snapshot.last_completed_run_id == "run-empty"
        assert "samples" in (snapshot.last_completed_error or "").lower()


# ---------------------------------------------------------------------------
# PostAnalysisWorker — queue depth warning
# ---------------------------------------------------------------------------


class TestQueueDepthWarning:
    def test_warning_logged_at_threshold(self, caplog: pytest.LogCaptureFixture) -> None:
        """A warning is logged when queue depth reaches the threshold."""
        started = threading.Event()
        release = threading.Event()

        def _block(_rid: str) -> None:
            started.set()
            release.wait(timeout=5.0)

        worker = PostAnalysisWorker(history_db=None)
        worker._run_post_analysis = _block

        # Schedule one to block the worker
        worker.schedule("run-0")
        assert started.wait(timeout=10.0)

        # Fill queue past threshold
        with caplog.at_level(logging.WARNING, logger="vibesensor.analysis.post_analysis"):
            for i in range(1, _WARN_QUEUE_DEPTH + 1):
                worker.schedule(f"run-{i}")

        release.set()
        worker.wait(timeout_s=5.0)

        assert any("queue depth" in r.message.lower() for r in caplog.records)


# ---------------------------------------------------------------------------
# RecordingStatusResponse enrichment
# ---------------------------------------------------------------------------


class TestLoggingStatusEnrichment:
    def test_status_includes_active_run_start_time(
        self, make_logger, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Status has the run's start time and its monotonic elapsed time.

        The Live page's elapsed timer uses ``elapsed_s``: ``start_time_utc`` is
        wrong while the Pi clock is unset, the monotonic clock never is.
        """
        mono = {"now": 1000.0}
        monkeypatch.setattr(time, "monotonic", lambda: mono["now"])
        logger = make_logger()

        assert (logger.status().start_time_utc, logger.status().elapsed_s) == (None, None)

        started = logger.start_recording()
        mono["now"] += 42.0
        status = logger.status()

        assert started.start_time_utc is not None
        assert status.start_time_utc == started.start_time_utc
        assert status.elapsed_s == pytest.approx(42.0)
        assert logger.stop_recording().elapsed_s is None


# ---------------------------------------------------------------------------
# Health snapshot enrichment
# ---------------------------------------------------------------------------


class TestHealthSnapshotEnrichment:
    def test_append_failure_shows_in_health_and_status_until_a_retry_succeeds(
        self, make_logger, failing_append_once_db, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A failed append counts its dropped row in health and status; a good retry clears it."""
        # The recorder waits between append retries; skip the real delays.
        monkeypatch.setattr("vibesensor.recording.recorder.time.sleep", lambda _s: None)
        logger = make_logger(history_db=failing_append_once_db)

        logger.start_recording()
        snapshot = logger._lifecycle.snapshot()
        assert snapshot is not None

        def append() -> None:
            logger._sample_flush.append_records(
                snapshot.run_id,
                snapshot.start_time_utc,
                snapshot.start_mono_s,
            )

        append()

        health = logger.health_snapshot()
        status = logger.status()
        # The fake registry has one active sensor, so the failed append dropped one row.
        assert health["samples_dropped"] == 1
        assert status.samples_dropped == 1
        assert "history append_samples failed" in str(status.write_error)

        append()

        assert logger.status().write_error is None
