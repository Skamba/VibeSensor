"""Docker E2E tests for history report and insights while a run is still recording."""

from __future__ import annotations

import json

import pytest

from tests_e2e._docker_edge_helpers import (
    _cleanup_run,
    _simulate,
    _wait_complete,
)
from tests_e2e.e2e_helpers import (
    api_json,
    api_request,
    history_run_ids,
    wait_for,
)

pytestmark = pytest.mark.e2e

_RECORDING_DETAIL = "Analysis is not available while recording is still active"


def test_report_and_insights_not_ready_states(e2e_env: dict[str, str]) -> None:
    base = e2e_env["base_url"]
    run_id = str(api_json(base, "/api/recording/start", method="POST")["run_id"])
    try:
        _simulate(e2e_env)
        insights_while = api_json(base, f"/api/history/{run_id}/insights", expected_status=422)
        assert insights_while == {"detail": _RECORDING_DETAIL}

        pdf_while = api_request(base, f"/api/history/{run_id}/report.pdf", expected_status=422)
        assert json.loads(pdf_while.body) == {"detail": _RECORDING_DETAIL}

        api_json(base, "/api/recording/stop", method="POST")
        wait_for(
            lambda: run_id in history_run_ids(base),
            timeout_s=20,
            message=f"history/status run {run_id} did not appear",
        )
        _wait_complete(base, run_id)
        insights = api_json(base, f"/api/history/{run_id}/insights")
        assert insights.get("findings"), f"expected findings for run {run_id}"
    finally:
        api_json(base, "/api/recording/stop", method="POST")
        _cleanup_run(base, run_id)
