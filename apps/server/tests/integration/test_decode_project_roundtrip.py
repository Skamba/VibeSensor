"""Decode/project integration test for the persistence reload boundary.

Domain meaning must survive analysis -> persistence -> history reload projection.
"""

from __future__ import annotations

import json

from test_support.analysis import run_analysis
from test_support.core import ALL_WHEEL_SENSORS
from test_support.history_db_lifecycle import create_completed_run
from test_support.synthetic_samples import make_fault_samples, make_noise_samples

from vibesensor.history.history_db import HistoryDB
from vibesensor.history.projection import project_persisted_analysis

_RUN_ID = "integration-roundtrip"


def _wheel_fault_samples() -> list[dict[str, object]]:
    return [
        *make_noise_samples(sensors=ALL_WHEEL_SENSORS, n_samples=15, speed_kmh=60.0),
        *make_fault_samples(
            fault_sensor="front-left",
            sensors=ALL_WHEEL_SENSORS,
            speed_kmh=80.0,
            n_samples=20,
        ),
    ]


def test_reprojecting_a_stored_analysis_changes_nothing(history_db: HistoryDB) -> None:
    """History re-serializes a stored analysis through the domain. What the analysis
    wrote is stored as it was, and findings, top causes, the most likely origin and
    the suitability checks come back from the reload projection as stored: strengths
    below the floor stay negative, the origin keeps its translatable explanation and
    its locations as the analysis named them."""
    summary = run_analysis(_wheel_fault_samples(), language="en")
    create_completed_run(history_db, _RUN_ID, analysis=summary)
    run = history_db.get_run(_RUN_ID)
    assert run is not None and run.analysis is not None

    stored = json.loads(json.dumps(dict(run.analysis.payload)))
    assert stored == json.loads(json.dumps(summary))
    assert stored["top_causes"], "the scenario no longer has a top cause"
    assert any(finding["amplitude_metric"]["value"] < 0 for finding in stored["findings"]), (
        "the scenario no longer has a finding below the floor"
    )

    projected = json.loads(json.dumps(project_persisted_analysis(run.analysis)[0]))

    for key in ("findings", "top_causes", "most_likely_origin", "run_suitability"):
        assert projected[key] == stored[key], key
