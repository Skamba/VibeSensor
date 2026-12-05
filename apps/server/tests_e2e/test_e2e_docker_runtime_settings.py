"""Docker E2E tests for runtime settings validation and transitions."""

from __future__ import annotations

import pytest

from tests_e2e.e2e_helpers import api_json

pytestmark = pytest.mark.e2e


@pytest.mark.usefixtures("restore_speed_source")
def test_speed_source_transitions_and_invalid_values(e2e_env: dict[str, str]) -> None:
    """A manual speed reaching a recorded run is covered by the manual-speed export journey."""
    base = e2e_env["base_url"]
    gps = api_json(base, "/api/settings/speed-source", method="PUT", body={"speed_source": "gps"})
    assert gps["speed_source"] == "gps"

    manual = api_json(
        base,
        "/api/settings/speed-source",
        method="PUT",
        body={"speed_source": "manual", "manual_speed_kph": 77},
    )
    assert manual["speed_source"] == "manual"
    assert float(manual["manual_speed_kph"]) == pytest.approx(77.0)

    obd2 = api_json(base, "/api/settings/speed-source", method="PUT", body={"speed_source": "obd2"})
    assert obd2["speed_source"] == "obd2"

    api_json(
        base,
        "/api/settings/speed-source",
        method="PUT",
        body={"speed_source": "manual", "manual_speed_kph": 77},
    )
    api_json(
        base,
        "/api/settings/speed-source",
        method="PUT",
        body={"speed_source": "invalid", "manual_speed_kph": 77},
        expected_status=422,
    )
    still_manual = api_json(base, "/api/settings/speed-source")
    assert still_manual["speed_source"] == "manual"
    assert float(still_manual["manual_speed_kph"]) == pytest.approx(77.0)
