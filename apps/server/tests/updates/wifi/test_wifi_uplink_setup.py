from __future__ import annotations

import os
import re
from pathlib import Path

import pytest
from test_support.update_status import build_update_status_harness
from updates._update_manager_test_helpers import FakeRunner

from vibesensor.common.exceptions import UpdateTransportError
from vibesensor.updates.runner import UpdateCommandExecutor
from vibesensor.updates.status.tracker import UpdateStatusTracker
from vibesensor.updates.wifi.wifi_uplink_setup import (
    UpdateWifiUplink,
    psk_passwd_file,
    ssid_security_modes,
)


@pytest.fixture(autouse=True)
def _no_rescan_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("vibesensor.updates.wifi.wifi_uplink_setup.UPLINK_RESCAN_DELAY_S", 0.0)


def _build_uplink(tmp_path: Path) -> tuple[UpdateWifiUplink, FakeRunner, UpdateStatusTracker]:
    runner = FakeRunner()
    status = build_update_status_harness(tmp_path / "state.json")
    commands = UpdateCommandExecutor(runner=runner, status=status)
    uplink = UpdateWifiUplink(commands=commands, status=status, wifi_ifname="wlan0")
    return uplink, runner, status


def _nmcli_terse(ssid: str, security: str) -> str:
    """A ``nmcli -t -f SSID,SECURITY`` line: terse mode escapes ``\\`` and ``:`` with ``\\``."""
    return ssid.replace("\\", "\\\\").replace(":", "\\:") + ":" + security


@pytest.mark.parametrize(
    "ssid",
    ["HomeNet", "Cafe:Guest", "Cafe\\Guest", "Guest\\", "a\\:b", ":Lobby:"],
    ids=["plain", "colon", "backslash", "trailing-backslash", "backslash-colon", "edge-colons"],
)
def test_a_secured_network_is_recognised_whatever_its_ssid_contains(ssid: str) -> None:
    """Missing this would skip the password check and try to join a WPA network open."""
    scan_output = "\n".join(
        [_nmcli_terse("Other\\", "WPA1"), _nmcli_terse(ssid, "WPA2 WPA3"), "OpenNet:--"]
    )

    assert ssid_security_modes(scan_output, ssid) == {"WPA2 WPA3"}
    assert ssid_security_modes(scan_output, "OpenNet") == set()
    assert ssid_security_modes(scan_output, ssid + "x") == set()


@pytest.mark.asyncio
@pytest.mark.parametrize("ssid", ["HomeNet", "Home\\Net\\"])
async def test_connect_requires_password_for_secured_network(
    tmp_path: Path,
    ssid: str,
) -> None:
    uplink, runner, _status = _build_uplink(tmp_path)
    runner.set_response("dev wifi list", 0, _nmcli_terse(ssid, "WPA2 WPA3") + "\n")

    with pytest.raises(
        UpdateTransportError,
        match="Wi-Fi password required for secured network",
    ):
        await uplink.connect(ssid, "")

    assert not [args for args, _ in runner.calls if "connect" in args or "add" in args]


@pytest.mark.asyncio
async def test_only_stale_uplink_profiles_are_deleted_before_a_new_one_is_made(
    tmp_path: Path,
) -> None:
    uplink, runner, _status = _build_uplink(tmp_path)
    # nmcli -t -f UUID,NAME: a profile name's ":" is escaped as "\\:".
    runner.set_response(
        "UUID,NAME",
        0,
        "u-1:VibeSensor-Uplink\nu-2:VibeSensor-AP\nu-3:VibeSensor-Uplink\\:old\nu-4:VibeSensor-Uplink\n",
    )

    await uplink.connect("OpenNet", "")

    deleted = [
        args[-1]
        for args, _ in runner.calls
        if args[:4] == ["nmcli", "connection", "delete", "uuid"]
    ]
    assert deleted == ["u-1", "u-4"]


def test_psk_passwd_file_escapes_what_nmcli_would_unescape_or_strip() -> None:
    assert psk_passwd_file("example-psk") == "802-11-wireless-security.psk:example-psk\n"
    assert psk_passwd_file(" a\\b:c ") == "802-11-wireless-security.psk:\\040a\\134b:c\\040\n"


@pytest.mark.asyncio
async def test_wifi_password_reaches_nmcli_through_memory_never_argv(tmp_path: Path) -> None:
    uplink, runner, _status = _build_uplink(tmp_path)
    # nmcli (here: a real reader of the same path) opens the passwd-file while
    # the command runs; afterwards the descriptor is closed.
    seen: list[str] = []
    original_run = runner.run

    async def reading_run(args, **kwargs):
        if "passwd-file" in args:
            seen.append(Path(args[args.index("passwd-file") + 1]).read_text())
        return await original_run(args, **kwargs)

    runner.run = reading_run

    await uplink.connect("HomeNet", "example-psk")

    assert all("example-psk" not in arg for args, _ in runner.calls for arg in args)
    configure, up = (args for args, _ in runner.calls[-2:])
    assert configure[-2:] == ["wifi-sec.key-mgmt", "wpa-psk"]
    assert up[-3:-1] == ["VibeSensor-Uplink", "passwd-file"]
    assert re.fullmatch(rf"/proc/{os.getpid()}/fd/\d+", up[-1])
    assert seen == ["802-11-wireless-security.psk:example-psk\n"]
    assert not Path(up[-1]).exists()


@pytest.mark.asyncio
async def test_open_network_is_brought_up_without_a_passwd_file(tmp_path: Path) -> None:
    uplink, runner, _status = _build_uplink(tmp_path)

    await uplink.connect("Cafe", "")

    configure, up = (args for args, _ in runner.calls[-2:])
    assert "wifi-sec.key-mgmt" not in configure
    assert up[-1] == "VibeSensor-Uplink"


@pytest.mark.asyncio
async def test_connect_retries_ssid_not_found_then_succeeds(
    tmp_path: Path,
) -> None:
    uplink, runner, tracker = _build_uplink(tmp_path)
    runner.set_response_sequence(
        "connection up VibeSensor-Uplink",
        (10, "", "Error: No network with SSID 'TestNet' found.\n"),
        (0, "", ""),
    )

    await uplink.connect("TestNet", "pass1234")

    assert any("rescanning and retrying" in line for line in tracker.status.log_tail)


@pytest.mark.asyncio
async def test_connect_fails_immediately_for_non_retryable_error(
    tmp_path: Path,
) -> None:
    uplink, runner, _status = _build_uplink(tmp_path)
    runner.set_response(
        "connection up VibeSensor-Uplink",
        10,
        "",
        "Error: Connection activation failed",
    )

    with pytest.raises(
        UpdateTransportError,
        match="Failed to connect to Wi-Fi 'TestNet'",
    ) as exc_info:
        await uplink.connect("TestNet", "pass1234")

    assert exc_info.value.detail == "Error: Connection activation failed"


@pytest.mark.asyncio
async def test_connect_exhausts_retryable_ssid_not_found_error(
    tmp_path: Path,
) -> None:
    uplink, runner, tracker = _build_uplink(tmp_path)
    runner.set_response(
        "connection up VibeSensor-Uplink",
        10,
        "",
        "Error: No network with SSID 'TestNet' found.\n",
    )

    with pytest.raises(
        UpdateTransportError,
        match="Failed to connect to Wi-Fi 'TestNet'",
    ) as exc_info:
        await uplink.connect("TestNet", "pass1234")

    assert exc_info.value.detail == "Error: No network with SSID 'TestNet' found.\n"
    assert any("rescanning and retrying" in line for line in tracker.status.log_tail)
