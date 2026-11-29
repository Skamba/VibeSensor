"""The built UI, in a real browser, against the real server and a simulator.

The Playwright smoke journeys run the pages against hand-written payloads; this
one mocks nothing, so a server change that keeps the generated types valid but
breaks a page fails here. Run it with ``make test-e2e-browser`` (it builds the
UI into the server package first and needs Playwright's Chromium).
"""

from __future__ import annotations

import os
import subprocess

import pytest

from tests_e2e.e2e_helpers import ROOT, simulator_command

pytestmark = [pytest.mark.e2e, pytest.mark.browser]

_UI_DIR = ROOT / "apps" / "ui"
# Longer than the test may run (pytest's 120 s timeout), so the sensors stream
# for the whole journey; the simulator is stopped as soon as the journey ends.
_SIMULATOR_DURATION_S = 180.0


def test_built_ui_records_a_drive_and_shows_its_diagnosis(ui_e2e_env: dict[str, str]) -> None:
    simulator = subprocess.Popen(
        simulator_command(
            base_url=ui_e2e_env["base_url"],
            sim_host=ui_e2e_env["sim_host"],
            sim_data_port=ui_e2e_env["sim_data_port"],
            sim_control_port=ui_e2e_env["sim_control_port"],
            gps_port=ui_e2e_env["sim_gps_port"],
            duration_s=_SIMULATOR_DURATION_S,
            speed_kmh=80.0,
        ),
        cwd=ROOT,
    )
    try:
        journey = subprocess.run(
            ["npm", "run", "test:real-server"],
            cwd=_UI_DIR,
            env={**os.environ, "VIBESENSOR_BASE_URL": ui_e2e_env["base_url"]},
            capture_output=True,
            text=True,
            check=False,
        )
        simulator_exit = simulator.poll()
    finally:
        simulator.terminate()
        simulator.wait(timeout=10)

    assert simulator_exit is None, f"the simulator stopped early with exit code {simulator_exit}"
    assert journey.returncode == 0, f"{journey.stdout[-6000:]}\n{journey.stderr[-2000:]}"
