"""The built UI, in a real browser, against the real server and a simulator.

The Playwright smoke journeys run the pages against hand-written payloads; this
one mocks nothing, so a server change that keeps the generated types valid but
breaks a page fails here. Run it with ``make test-e2e-browser`` (it builds the
UI into the server package first and needs Playwright's Chromium).
"""

from __future__ import annotations

import os
import signal
import subprocess
from contextlib import suppress

import pytest

from tests_e2e.e2e_helpers import ROOT, finish_simulator, start_simulator

pytestmark = [pytest.mark.e2e, pytest.mark.browser]

_UI_DIR = ROOT / "apps" / "ui"
# Longer than the test may run (pytest's 120 s timeout), so the sensors stream
# for the whole journey; the simulator is stopped as soon as the journey ends.
_SIMULATOR_DURATION_S = 180.0
# Inside pytest's 120 s timeout, which also covers starting the server: past it
# the journey is stopped here, with its output, rather than by pytest without it.
_JOURNEY_TIMEOUT_S = 100.0


def test_built_ui_records_a_drive_and_shows_its_diagnosis(ui_e2e_env: dict[str, str]) -> None:
    simulator = start_simulator(ui_e2e_env, duration_s=_SIMULATOR_DURATION_S, speed_kmh=80.0)
    try:
        # Its own session, so npm, Playwright and Chromium are stopped together.
        journey = subprocess.Popen(
            ["npm", "run", "test:real-server"],
            cwd=_UI_DIR,
            env={**os.environ, "VIBESENSOR_BASE_URL": ui_e2e_env["base_url"]},
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        try:
            stdout, stderr = journey.communicate(timeout=_JOURNEY_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            os.killpg(journey.pid, signal.SIGKILL)
            stdout, stderr = journey.communicate()
            pytest.fail(
                f"the journey did not finish in {_JOURNEY_TIMEOUT_S:.0f} s\n"
                f"{stdout[-6000:]}\n{stderr[-2000:]}"
            )
        finally:
            # Whatever of the journey is still running (none after a clean exit).
            with suppress(ProcessLookupError):
                os.killpg(journey.pid, signal.SIGKILL)
        simulator_exit = simulator.poll()
    finally:
        simulator.terminate()
        finish_simulator(simulator, timeout_s=10.0)

    assert simulator_exit is None, f"the simulator stopped early with exit code {simulator_exit}"
    assert journey.returncode == 0, f"{stdout[-6000:]}\n{stderr[-2000:]}"
