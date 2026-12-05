"""The UI waits longer for each Bluetooth OBD request than the server allows it.

The server bounds each OBD helper call (the privileged helper kills it at that
budget) and answers with the reason. A UI timeout shorter than that budget
aborts first and shows a bare timeout instead of the server's answer.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from vibesensor.common.privileged_helper import PrivilegedResult
from vibesensor.speed.obd.admin_client import ObdAdminClient
from vibesensor.speed.obd.service import ObdService

_SPEED_SOURCE_API = Path(__file__).resolve().parents[3] / "ui" / "src" / "api" / "speed_source.ts"
_DEVICE = (
    '{"mac_address": "02:00:00:00:00:4D", "name": null, "paired": true,'
    ' "trusted": true, "connected": true, "rfcomm_channel": 1}'
)


def _ui_timeout_ms(name: str) -> int:
    match = re.search(
        rf"^const {name} = ([0-9_]+);$",
        _SPEED_SOURCE_API.read_text(encoding="utf-8"),
        re.MULTILINE,
    )
    assert match is not None, f"{name} not found in {_SPEED_SOURCE_API}"
    return int(match.group(1).replace("_", ""))


def _server_budgets_s() -> dict[str, int]:
    """Each helper call's budget, as the real client passes it to the privileged helper."""
    budgets: dict[str, int] = {}

    def runner(args: list[str], timeout_s: int) -> PrivilegedResult:
        budgets[args[0]] = timeout_s
        if args[0] == "scan":
            return PrivilegedResult(0, '{"devices": []}', "")
        return PrivilegedResult(0, f'{{"device": {_DEVICE}}}', "")

    client = ObdAdminClient(runner=runner)
    # The scan route calls the service with its default scan length.
    ObdService.scan_obd_devices(_ServiceView(client))  # type: ignore[arg-type]
    client.pair_device("02:00:00:00:00:4D")
    client.device_info("02:00:00:00:00:4D")
    return budgets


class _ServiceView:
    """Just what ``ObdService.scan_obd_devices`` reads, so its default is the one used."""

    def __init__(self, client: ObdAdminClient) -> None:
        self._admin_client = client


@pytest.mark.parametrize(
    ("ui_constant", "helper_command"),
    [
        ("OBD_SCAN_TIMEOUT_MS", "scan"),
        ("OBD_PAIR_TIMEOUT_MS", "pair"),
        ("OBD_STATUS_TIMEOUT_MS", "info"),
    ],
)
def test_the_ui_waits_longer_than_the_server_allows_the_helper(
    ui_constant: str, helper_command: str
) -> None:
    server_budget_s = _server_budgets_s()[helper_command]
    # A few seconds of margin for the request and the answer around the helper.
    assert _ui_timeout_ms(ui_constant) >= (server_budget_s + 5) * 1000
