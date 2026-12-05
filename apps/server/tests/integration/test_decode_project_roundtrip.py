"""Decode/project integration tests for the persistence reload boundary.

These tests keep ownership of domain meaning across:
analysis -> persistence -> history-service reload projection.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from test_support.analysis import sample_columns_of, sample_peaks_of, sensor_frames_from_mappings
from test_support.core import ALL_WHEEL_SENSORS, standard_metadata
from test_support.persisted_analysis import make_persisted_analysis
from test_support.synthetic_samples import make_fault_samples, make_noise_samples

from vibesensor.analysis._run_input import build_diagnostics_run_input
from vibesensor.analysis.run_analysis import AnalysisResult, analyze_run
from vibesensor.analysis.summary_payload import analysis_result_to_summary
from vibesensor.history.history_db import HistoryDB
from vibesensor.history.projection import project_analysis_summary
from vibesensor.history.records import StoredHistoryRun
from vibesensor.recording.run_metadata import run_metadata_from_mapping

# -- helpers ---------------------------------------------------------------

_RUN_ID = "integration-roundtrip"


def _run_analysis() -> AnalysisResult:
    """Run analysis on a wheel-fault scenario."""
    meta = standard_metadata(language="en")
    samples: list[dict[str, Any]] = []
    samples.extend(make_noise_samples(sensors=ALL_WHEEL_SENSORS, n_samples=15, speed_kmh=60.0))
    samples.extend(
        make_fault_samples(
            fault_sensor="front-left",
            sensors=ALL_WHEEL_SENSORS,
            speed_kmh=80.0,
            n_samples=20,
        )
    )
    frames = sensor_frames_from_mappings(samples)
    return analyze_run(
        build_diagnostics_run_input(
            run_metadata_from_mapping(meta),
            sample_columns_of(frames),
            sample_peaks_of(frames),
            file_name="roundtrip",
        ),
        lang="en",
        file_name="roundtrip",
    )


def _persist_and_reload(tmp_path: Path, summary: dict[str, Any]) -> StoredHistoryRun:
    """Persist summary to HistoryDB and reload as a run payload."""
    db = HistoryDB(tmp_path / "roundtrip.db")
    try:
        db.create_run(
            _RUN_ID,
            "2026-01-01T00:00:00Z",
            run_metadata_from_mapping(
                {
                    "run_id": _RUN_ID,
                    "start_time_utc": "2026-01-01T00:00:00Z",
                    **standard_metadata(),
                }
            ),
        )
        db.finalize_run(_RUN_ID, "2026-01-01T00:01:00Z")
        db.store_analysis(_RUN_ID, make_persisted_analysis(summary))
        run = db.get_run(_RUN_ID)
    finally:
        db.close()
    assert run is not None
    return run


def _reproject(analysis_blob: dict[str, Any]) -> dict[str, Any]:
    """Re-serialize domain-owned fields through TestRun reconstruction."""
    projected, _ = project_analysis_summary(analysis_blob)
    return dict(projected)


def _extract_domain_meaning(summary: dict[str, Any]) -> dict[str, Any]:
    """Extract a normalised set of domain-meaning fields for comparison."""
    top_causes = summary.get("top_causes", [])
    origin = summary.get("most_likely_origin", {})
    suitability = summary.get("run_suitability", [])

    first_cause = top_causes[0] if top_causes else {}
    suitability_states = {
        c["check_key"]: c["state"]
        for c in suitability
        if isinstance(c, dict) and "check_key" in c and "state" in c
    }
    return {
        "finding_key": first_cause.get("finding_key"),
        "suspected_source": first_cause.get("suspected_source"),
        "confidence": first_cause.get("confidence"),
        "confidence_level": first_cause.get("confidence_level"),
        "origin_location": origin.get("location"),
        "origin_source": origin.get("suspected_source"),
        "suitability_states": suitability_states,
    }


# -- T9.20: Analysis produces wired domain aggregates ---------------------


# -- T9.21+T9.22: Persist → reload → project preserves domain meaning -----


def test_persist_reload_project_preserves_domain_meaning(tmp_path: Path) -> None:
    """Summary persisted to DB and reloaded through domain reconstruction
    must carry the same domain meaning as the direct analysis output."""
    result = _run_analysis()
    direct_summary = analysis_result_to_summary(result)
    run = _persist_and_reload(tmp_path, direct_summary)

    analysis_blob = run.analysis
    assert analysis_blob is not None
    reconstructed = _reproject(dict(analysis_blob.payload))

    direct_meaning = _extract_domain_meaning(direct_summary)
    reloaded_meaning = _extract_domain_meaning(reconstructed)

    assert direct_meaning["finding_key"] == reloaded_meaning["finding_key"]
    assert direct_meaning["suspected_source"] == reloaded_meaning["suspected_source"]
    assert direct_meaning["confidence"] == pytest.approx(reloaded_meaning["confidence"])
    assert direct_meaning["confidence_level"] == reloaded_meaning["confidence_level"]
    # Origin location may differ in casing (title-cased by projector) — compare lowered
    assert (direct_meaning["origin_location"] or "").lower() == (
        reloaded_meaning["origin_location"] or ""
    ).lower()
    assert direct_meaning["origin_source"] == reloaded_meaning["origin_source"]
    assert direct_meaning["suitability_states"] == reloaded_meaning["suitability_states"]


def test_reprojecting_a_stored_analysis_changes_nothing(tmp_path: Path) -> None:
    """History re-serializes a stored analysis through the domain. Findings,
    top causes and the most likely origin must come back as analysis wrote
    them: strengths below the floor stay negative, the origin keeps its
    translatable explanation and its locations as the analysis named them."""
    run = _persist_and_reload(tmp_path, analysis_result_to_summary(_run_analysis()))
    assert run.analysis is not None
    stored = json.loads(json.dumps(dict(run.analysis.payload)))
    assert any(finding["amplitude_metric"]["value"] < 0 for finding in stored["findings"]), (
        "the scenario no longer has a finding below the floor"
    )

    projected = json.loads(json.dumps(_reproject(stored)))

    for key in ("findings", "top_causes", "most_likely_origin", "run_suitability"):
        assert projected[key] == stored[key], key
