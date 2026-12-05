"""Shared helpers for focused Docker E2E edge-case tests."""

from __future__ import annotations

from tests_e2e.e2e_helpers import (
    ANALYZABLE_SIM_DURATION_S,
    api_json,
    run_simulator,
    wait_run_status,
)

FORBIDDEN_PLACEHOLDERS = (" null ", " none ", " nan ", " undefined ", "{{", "}}")

# Well inside pytest's 120 s per-test timeout, so a run that never finishes fails
# here with its state rather than being killed without it.
_RUN_FINISH_TIMEOUT_S = 45.0


def _simulate(
    e: dict[str, str],
    *,
    duration: float = ANALYZABLE_SIM_DURATION_S,
    count: int = 4,
    names: str | None = None,
) -> None:
    """Run the simulator; the default duration is long enough for post-analysis."""
    run_simulator(
        e,
        duration_s=duration,
        count=count,
        names=names or "front-left,front-right,rear-left,rear-right",
    )


def _cleanup_run(base_url: str, run_id: str) -> None:
    api_json(base_url, f"/api/history/{run_id}", method="DELETE", expected_status=(200, 404, 409))


def _wait_complete(base_url: str, run_id: str, *, timeout_s: float = _RUN_FINISH_TIMEOUT_S) -> dict:
    """Wait until the run finishes; fail at once, with its state, if it ends in ``error``."""
    run = wait_run_status(base_url, run_id, statuses=("complete", "error"), timeout_s=timeout_s)
    assert run["status"] == "complete", _run_status_context(run)
    return run


def _assert_no_placeholders(text: str) -> None:
    padded = f" {text} "
    for token in FORBIDDEN_PLACEHOLDERS:
        assert token not in padded


def _run_status_context(run: dict) -> str:
    return (
        f"run_id={run.get('run_id')} "
        f"status={run.get('status')} "
        f"sample_count={run.get('sample_count')} "
        f"error_message={run.get('error_message')!r}"
    )
