"""Post-analysis of one stored run, as straight-line steps.

``analyze_stored_run`` runs these steps in order and logs one structured
``post_analysis_step`` line per step (status ``ok`` or ``failed``, plus timing
and step details):

1. ``load_run`` loads metadata, the kept summary rows (a light pass picks at
   most 12,000 before any row is decoded) and the memory-mapped raw capture.
2. ``build_input`` recomputes the rows' FFT peaks from the raw capture when it
   is available (``PostAnalysisRunInput``), then releases the raw capture.
3. ``analyze`` runs the summary analysis (findings, top causes, most likely
   origin) that both the UI and the PDF report read.
4. ``persist_analysis`` stores the persisted analysis.

An error of any step ends the analysis; ``PostAnalysisWorker`` retries it or
stores it as the run's error.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

from vibesensor.analysis.post_analysis_input import (
    PostAnalysisRunInput,
    build_post_analysis_input,
)
from vibesensor.analysis.post_analysis_loader import load_post_analysis_run
from vibesensor.common.json_types import JsonObject
from vibesensor.common.structured_logging import log_extra
from vibesensor.summary.persisted_analysis import PersistedAnalysis

if TYPE_CHECKING:
    from vibesensor.history.history_db import HistoryDB

LOGGER = logging.getLogger(__name__)

# Builds the stored analysis of one run; the worker tests inject their own.
PostAnalysisRunner = Callable[[PostAnalysisRunInput], PersistedAnalysis]


def analyze_stored_run(run_id: str, db: HistoryDB, analysis_runner: PostAnalysisRunner) -> None:
    """Analyse one stored run and store the result."""
    analysis_start = time.monotonic()
    LOGGER.info(
        "Analysis started for run %s",
        run_id,
        extra=log_extra(event="post_analysis_started", run_id=run_id),
    )
    with _step(run_id, "load_run") as details:
        run = load_post_analysis_run(run_id=run_id, db=db)
        details.update(
            sample_count=len(run.samples),
            raw_capture_available=run.raw_capture is not None,
            raw_capture_manifest_available=run.raw_capture_manifest is not None,
        )
    with _step(run_id, "build_input") as details:
        run_input = build_post_analysis_input(run)
        # Release the mapped raw capture before the analysis allocates its own working set.
        del run
        details.update(
            summary_row_count=len(run_input.run.samples),
            raw_capture_available=run_input.raw_replay_metadata["raw_capture_available"],
            sampling_method=run_input.run.sampling.method,
        )
    with _step(run_id, "analyze"):
        analysis = analysis_runner(run_input)
    with _step(run_id, "persist_analysis"):
        db.store_analysis(run_id, analysis)

    duration_s = time.monotonic() - analysis_start
    LOGGER.info(
        "Analysis completed for run %s: %d samples in %.2fs",
        run_id,
        len(run_input.run.samples),
        duration_s,
        extra=log_extra(
            event="post_analysis_completed",
            run_id=run_id,
            sample_count=len(run_input.run.samples),
            duration_s=round(duration_s, 3),
        ),
    )


@contextmanager
def _step(run_id: str, step_name: str) -> Iterator[JsonObject]:
    """Time one step and log it once on exit.

    The body adds step details to the yielded dict. An exception is logged as
    ``failed`` and re-raised.
    """
    details: JsonObject = {}
    status = "ok"
    step_start = time.monotonic()
    try:
        yield details
    except BaseException as exc:
        status = "failed"
        details["error_message"] = str(exc)
        raise
    finally:
        duration_ms = max(0, int(round((time.monotonic() - step_start) * 1000)))
        log_fn = LOGGER.warning if status == "failed" else LOGGER.info
        log_fn(
            "Post-analysis step %s for run %s: %s (%d ms)",
            step_name,
            run_id,
            status,
            duration_ms,
            extra=log_extra(
                event="post_analysis_step",
                run_id=run_id,
                step=step_name,
                step_status=status,
                duration_ms=duration_ms,
                details=details,
            ),
        )
