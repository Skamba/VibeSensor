"""A stored analysis comes back from the database and History as it was written."""

from __future__ import annotations

import json

from test_support.analysis import run_analysis
from test_support.core import ALL_WHEEL_SENSORS
from test_support.history_db_lifecycle import create_completed_run
from test_support.synthetic_samples import make_fault_samples, make_noise_samples

from vibesensor.history.history_db import HistoryDB
from vibesensor.history.projection import project_history_run_record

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


def test_history_serves_a_stored_analysis_as_the_analysis_wrote_it(history_db: HistoryDB) -> None:
    summary = json.loads(json.dumps(run_analysis(_wheel_fault_samples(), language="en")))
    assert summary["top_causes"], "the scenario no longer has a top cause"
    assert any(finding["amplitude_metric"]["value"] < 0 for finding in summary["findings"]), (
        "the scenario no longer has a finding below the floor"
    )
    create_completed_run(history_db, _RUN_ID, analysis=summary)
    run = history_db.get_run(_RUN_ID)
    assert run is not None and run.analysis is not None

    assert dict(run.analysis) == summary
    served = project_history_run_record(run)["analysis"]
    # Why raw evidence was not used is worked out anew for each request.
    del served["analysis_metadata"]["fallback_reasons"]
    assert served == summary
