"""Every root command the updater sends passes the root-side allowlist wrapper.

The wrapper (``root-helpers/vibesensor_update_allowlist.sh``) is what root
runs for the updater's ``privileged=True`` commands. The commands here are
recorded from the updater's own code paths, so a wrapper that drops one of
them, or updater code that starts sending a new one, fails this test instead
of failing every update on a device.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from _update_manager_test_helpers import FakeRunner, patch_validation_environment
from test_support.update_status import build_update_status_harness

from vibesensor.common.exceptions import UpdateError
from vibesensor.updates.job import UpdateJob
from vibesensor.updates.models import UpdateRequest, UpdateTransport
from vibesensor.updates.runner import UpdateCommandExecutor
from vibesensor.updates.usb_status import UsbInternetStatusService
from vibesensor.updates.validation import validate_prerequisites
from vibesensor.updates.venv_slots import VenvSlots
from vibesensor.updates.wifi.wifi_hotspot_recovery import UpdateHotspot
from vibesensor.updates.wifi.wifi_uplink_setup import UPLINK_CONNECTION_NAME, UpdateWifiUplink

_WRAPPER = Path(__file__).resolve().parents[2] / "root-helpers" / "vibesensor_update_allowlist.sh"


async def _record_privileged_commands(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> list[list[str]]:
    """Drive every updater path that sends a root command; return those commands."""
    monkeypatch.setattr("vibesensor.updates.wifi.wifi_uplink_setup.UPLINK_RESCAN_DELAY_S", 0)
    runner = FakeRunner()
    status = build_update_status_harness(tmp_path / "state.json")
    commands = UpdateCommandExecutor(runner=runner, status=status)

    with patch_validation_environment():
        await validate_prerequisites(
            commands=commands,
            status=status,
            slots=VenvSlots(tmp_path / "venv"),
            request=UpdateRequest(transport=UpdateTransport.wifi, ssid="Home", password=""),
        )

    uplink = UpdateWifiUplink(commands=commands, status=status, wifi_ifname="wlan0")
    # A stale uplink profile to delete, and a first connect that misses the SSID.
    runner.set_response("UUID,NAME", 0, f"0b5e-uuid:{UPLINK_CONNECTION_NAME}\n")
    runner.set_response_sequence(
        "connection up VibeSensor-Uplink", (10, "", "Error: No network with SSID 'Home'")
    )
    await uplink.connect("Home", "")  # open network: scan first
    await uplink.connect("Home", "secret-password")
    runner.set_response("connection modify", 4, "", "Error: invalid property")
    with pytest.raises(UpdateError):
        await uplink.connect("Home", "secret-password")

    hotspot = UpdateHotspot(commands=commands, status=status, ap_con_name="VibeSensor-AP")
    await hotspot.stop()
    await hotspot.restore()

    usb0 = tmp_path / "net" / "usb0"
    usb0.mkdir(parents=True)
    (usb0 / "device").symlink_to(tmp_path / "devices" / "usb1")
    await UsbInternetStatusService(runner=runner, sys_class_net=usb0.parent).snapshot(activate=True)

    runner.set_response("systemd-run", 1, "", "Failed to start transient timer unit")
    job = UpdateJob(
        status=status,
        commands=commands,
        transports={},
        release_fetcher=None,  # type: ignore[arg-type]
        stager=None,  # type: ignore[arg-type]
        firmware_refresher=None,  # type: ignore[arg-type]
        installer=None,  # type: ignore[arg-type]
        slots=None,  # type: ignore[arg-type]
        repo=tmp_path,
    )
    assert await job._schedule_restart()

    return [args for args, options in runner.calls if options["privileged"]]


def _fake_tools(bin_dir: Path) -> None:
    bin_dir.mkdir()
    for name in ("nmcli", "python3", "systemctl", "systemd-run"):
        tool = bin_dir / name
        tool.write_text('#!/bin/sh\necho "$0 $*"\n', encoding="utf-8")
        tool.chmod(0o755)


@pytest.mark.asyncio
async def test_every_root_command_the_updater_sends_passes_the_allowlist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    privileged = await _record_privileged_commands(tmp_path, monkeypatch)
    distinct = sorted({tuple(args) for args in privileged})
    passwd_file = f"/proc/{os.getpid()}/fd/"
    # The full set, so the drive above stays complete as the updater changes.
    assert [
        " ".join("<passwd-file>" if arg.startswith(passwd_file) else arg for arg in args)
        for args in distinct
    ] == [
        "nmcli --wait 15 device up usb0",
        "nmcli --wait 30 connection up VibeSensor-Uplink",
        "nmcli --wait 30 connection up VibeSensor-Uplink passwd-file <passwd-file>",
        "nmcli -t -f SSID,SECURITY dev wifi list ifname wlan0 --rescan yes",
        "nmcli -t -f SSID,SIGNAL,CHAN,FREQ dev wifi list ifname wlan0 --rescan yes",
        "nmcli -t -f UUID,NAME connection show",
        "nmcli connection add type wifi ifname wlan0 con-name VibeSensor-Uplink autoconnect no "
        "ssid Home",
        "nmcli connection delete VibeSensor-Uplink",
        "nmcli connection delete uuid 0b5e-uuid",
        "nmcli connection down VibeSensor-AP",
        "nmcli connection down VibeSensor-Uplink",
        "nmcli connection modify VibeSensor-Uplink autoconnect no ipv4.method auto "
        "ipv4.ignore-auto-dns yes ipv4.dns 1.1.1.1,1.0.0.1 ipv6.method ignore",
        "nmcli connection modify VibeSensor-Uplink autoconnect no ipv4.method auto "
        "ipv4.ignore-auto-dns yes ipv4.dns 1.1.1.1,1.0.0.1 ipv6.method ignore "
        "wifi-sec.key-mgmt wpa-psk",
        "nmcli connection up VibeSensor-AP",
        "python3 -c pass",
        "systemctl restart vibesensor.service",
        "systemd-run --unit vibesensor-post-update-restart --on-active=2s systemctl restart "
        "vibesensor.service",
    ]
    bin_dir = tmp_path / "bin"
    _fake_tools(bin_dir)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        # The privileged helper names the requesting process; here, this one,
        # whose in-memory passwd-file the Wi-Fi connect step named.
        "VIBESENSOR_PEER_PID": str(os.getpid()),
    }

    refused = []
    for args in distinct:
        result = subprocess.run(
            ["bash", str(_WRAPPER), *args], capture_output=True, text=True, env=env, check=False
        )
        if result.returncode != 0 or result.stdout != f"{bin_dir / args[0]} {' '.join(args[1:])}\n":
            refused.append((args, result.returncode, result.stderr.strip()))

    assert refused == []
