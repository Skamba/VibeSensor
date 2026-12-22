from __future__ import annotations

from pathlib import Path

import pytest
from _update_manager_test_helpers import FakeRunner

from vibesensor.common.command_result import CommandResult
from vibesensor.updates.usb_status import UsbInternetStatusService


def _make_usb_interface(
    sys_class_net: Path,
    *,
    interface_name: str,
    driver_name: str,
    carrier_on: bool | None = None,
) -> None:
    interface_dir = sys_class_net / interface_name
    interface_dir.mkdir(parents=True)
    device_dir = sys_class_net.parent.parent / "devices" / interface_name / "usb-bus"
    device_dir.mkdir(parents=True)
    driver_dir = sys_class_net.parent.parent / "drivers" / driver_name
    driver_dir.mkdir(parents=True)
    (device_dir / "driver").symlink_to(driver_dir)
    (interface_dir / "device").symlink_to(device_dir)
    if carrier_on is not None:
        (interface_dir / "carrier").write_text("1\n" if carrier_on else "0\n", encoding="utf-8")


class _UsbActivationRunner(FakeRunner):
    def __init__(self) -> None:
        super().__init__()
        self._activation_attempted = False

    async def run(
        self,
        args: list[str],
        *,
        timeout: float = 30,
        env: dict[str, str] | None = None,
        privileged: bool = False,
    ) -> CommandResult:
        self.calls.append((list(args), {"timeout": timeout, "env": env, "privileged": privileged}))
        joined = " ".join(args)
        if "nmcli --wait 15 device up eth0" in joined:
            self._activation_attempted = True
            return CommandResult(0, "", "")
        if "nmcli -t -f DEVICE,TYPE,STATE,CONNECTION device status" in joined:
            if self._activation_attempted:
                return CommandResult(0, "eth0:ethernet:connected:iPhone USB\n", "")
            return CommandResult(0, "eth0:ethernet:unavailable:--\n", "")
        if "ip -4 -o addr show dev eth0 scope global" in joined:
            if self._activation_attempted:
                return CommandResult(
                    0,
                    "2: eth0    inet 172.20.10.2/28 brd 172.20.10.15 scope global eth0\n",
                    "",
                )
            return CommandResult(0, "", "")
        if "ip -4 route show default dev eth0" in joined:
            if self._activation_attempted:
                return CommandResult(
                    0,
                    "default via 172.20.10.1 dev eth0 proto dhcp src 172.20.10.2 metric 100\n",
                    "",
                )
            return CommandResult(0, "", "")
        return self.default_response


@pytest.mark.asyncio
async def test_usb_internet_snapshot_reports_not_detected_without_usb_interfaces(
    tmp_path: Path,
) -> None:
    sys_class_net = tmp_path / "sys" / "class" / "net"
    sys_class_net.mkdir(parents=True)
    (sys_class_net / "lo").mkdir()
    service = UsbInternetStatusService(runner=FakeRunner(), sys_class_net=sys_class_net)

    snapshot = await service.snapshot()

    assert snapshot.detected is False
    assert snapshot.usable is False
    assert snapshot.interface_name is None
    assert snapshot.diagnostic == "No USB network interface is currently detected."


@pytest.mark.asyncio
async def test_usb_internet_snapshot_prefers_connected_ipheth_interface(tmp_path: Path) -> None:
    sys_class_net = tmp_path / "sys" / "class" / "net"
    sys_class_net.mkdir(parents=True)
    _make_usb_interface(
        sys_class_net,
        interface_name="usb0",
        driver_name="ipheth",
        carrier_on=True,
    )

    runner = FakeRunner()
    runner.set_response(
        "nmcli -t -f DEVICE,TYPE,STATE,CONNECTION device status",
        0,
        "usb0:ethernet:connected:Pim\\:s phone \\\\ USB\n",  # nmcli -t escapes ":" and "\\"
    )
    runner.set_response(
        "ip -4 -o addr show dev usb0 scope global",
        0,
        "2: usb0    inet 172.20.10.2/28 brd 172.20.10.15 scope global usb0\n",
    )
    runner.set_response(
        "ip -4 route show default dev usb0",
        0,
        "default via 172.20.10.1 dev usb0 proto dhcp src 172.20.10.2 metric 100\n",
    )
    service = UsbInternetStatusService(runner=runner, sys_class_net=sys_class_net)

    snapshot = await service.snapshot()

    assert snapshot.detected is True
    assert snapshot.usable is True
    assert snapshot.interface_name == "usb0"
    assert snapshot.connection_name == "Pim:s phone \\ USB"
    assert snapshot.driver == "ipheth"
    assert snapshot.ipv4_addresses == ("172.20.10.2/28",)
    assert snapshot.gateway == "172.20.10.1"
    assert snapshot.has_default_route is True
    assert snapshot.diagnostic == "USB internet is ready on 'usb0'."


@pytest.mark.asyncio
async def test_usb_internet_snapshot_can_activate_detected_but_unavailable_interface(
    tmp_path: Path,
) -> None:
    sys_class_net = tmp_path / "sys" / "class" / "net"
    sys_class_net.mkdir(parents=True)
    _make_usb_interface(
        sys_class_net,
        interface_name="eth0",
        driver_name="ipheth",
        carrier_on=True,
    )

    runner = _UsbActivationRunner()
    service = UsbInternetStatusService(runner=runner, sys_class_net=sys_class_net)

    snapshot = await service.snapshot()

    activation_calls = [opts for args, opts in runner.calls if "up" in args]
    assert [opts["privileged"] for opts in activation_calls] == [True]
    assert snapshot.detected is True
    assert snapshot.usable is True
    assert snapshot.interface_name == "eth0"
    assert snapshot.connection_name == "iPhone USB"
    assert snapshot.driver == "ipheth"
    assert snapshot.ipv4_addresses == ("172.20.10.2/28",)
    assert snapshot.gateway == "172.20.10.1"
    assert snapshot.has_default_route is True
    assert snapshot.diagnostic == "USB internet is ready on 'eth0'."


@pytest.mark.asyncio
async def test_usb_internet_snapshot_reports_activation_failure_in_diagnostic(
    tmp_path: Path,
) -> None:
    sys_class_net = tmp_path / "sys" / "class" / "net"
    sys_class_net.mkdir(parents=True)
    _make_usb_interface(
        sys_class_net,
        interface_name="eth0",
        driver_name="ipheth",
        carrier_on=True,
    )

    runner = FakeRunner()
    runner.set_response(
        "device up eth0", 4, "", "Error: Connection activation failed: device not ready"
    )
    runner.set_response("device status", 0, "eth0:ethernet:unavailable:--\n")
    service = UsbInternetStatusService(runner=runner, sys_class_net=sys_class_net)

    snapshot = await service.snapshot()

    assert snapshot.detected is True
    assert snapshot.usable is False
    assert snapshot.interface_name == "eth0"
    assert snapshot.driver == "ipheth"
    assert snapshot.has_default_route is False
    assert (
        snapshot.diagnostic
        == "USB interface 'eth0' is detected, but NetworkManager reports state 'unavailable'. "
        "Auto-activation failed (Error: Connection activation failed: device not ready)."
    )


@pytest.mark.asyncio
async def test_usb_internet_snapshot_reports_no_carrier_hint_without_activation(
    tmp_path: Path,
) -> None:
    sys_class_net = tmp_path / "sys" / "class" / "net"
    sys_class_net.mkdir(parents=True)
    _make_usb_interface(
        sys_class_net,
        interface_name="eth0",
        driver_name="ipheth",
        carrier_on=False,
    )

    runner = FakeRunner()
    runner.set_response(
        "nmcli -t -f DEVICE,TYPE,STATE,CONNECTION device status",
        0,
        "eth0:ethernet:unavailable:--\n",
    )
    runner.set_response("ip -4 -o addr show dev eth0 scope global", 0, "")
    runner.set_response("ip -4 route show default dev eth0", 0, "")
    service = UsbInternetStatusService(runner=runner, sys_class_net=sys_class_net)

    snapshot = await service.snapshot()

    assert snapshot.detected is True
    assert snapshot.usable is False
    assert snapshot.interface_name == "eth0"
    assert (
        snapshot.diagnostic == "USB interface 'eth0' is detected, but link carrier is off. "
        "Enable USB tethering/personal hotspot and trust this Pi on the phone."
    )
    assert not any("device up eth0" in " ".join(call[0]) for call in runner.calls)


@pytest.mark.asyncio
async def test_usb_interface_is_found_by_its_usb_device_path_and_needs_a_default_route(
    tmp_path: Path,
) -> None:
    sys_class_net = tmp_path / "sys" / "class" / "net"
    sys_class_net.mkdir(parents=True)
    # r8152 is not a known tethering driver: only the USB device path identifies it.
    _make_usb_interface(sys_class_net, interface_name="eth1", driver_name="r8152", carrier_on=True)
    runner = FakeRunner()
    runner.set_response(
        "nmcli -t -f DEVICE,TYPE,STATE,CONNECTION device status",
        0,
        "eth1:ethernet:connected:USB LAN\n",
    )
    runner.set_response(
        "ip -4 -o addr show dev eth1 scope global",
        0,
        "3: eth1    inet 192.168.8.20/24 brd 192.168.8.255 scope global eth1\n",
    )
    runner.set_response("ip -4 route show default dev eth1", 0, "")
    service = UsbInternetStatusService(runner=runner, sys_class_net=sys_class_net)

    snapshot = await service.snapshot()

    assert snapshot.detected is True
    assert snapshot.interface_name == "eth1"
    assert snapshot.connection_name == "USB LAN"
    assert snapshot.has_default_route is False
    assert snapshot.usable is False


def _make_sysfs_interface(
    sys_root: Path, interface_name: str, device_path: str | None, driver: str | None
) -> None:
    """``/sys/class/net/<name>`` as the kernel lays it out: a link into ``/sys/devices``."""
    devices = sys_root / "devices"
    if device_path is None:
        net_dir = devices / "virtual" / "net" / interface_name
        net_dir.mkdir(parents=True)
    else:
        device_dir = devices / device_path
        net_dir = device_dir / "net" / interface_name
        net_dir.mkdir(parents=True)
        (net_dir / "device").symlink_to(device_dir)
        if driver is not None:
            driver_dir = sys_root / "bus" / "drivers" / driver
            driver_dir.mkdir(parents=True, exist_ok=True)
            (device_dir / "driver").symlink_to(driver_dir)
    (sys_root / "class" / "net" / interface_name).symlink_to(net_dir)


@pytest.mark.asyncio
async def test_the_hotspot_radio_is_never_taken_for_usb_internet(tmp_path: Path) -> None:
    """Activation runs ``nmcli device up`` on the candidate; on wlan0 it would end the hotspot."""
    sys_root = tmp_path / "sys"
    (sys_root / "class" / "net").mkdir(parents=True)
    soc = "platform/soc"
    _make_sysfs_interface(
        sys_root, "wlan0", f"{soc}/3f300000.mmcnr/mmc_host/mmc1/mmc1:0001:1", "brcmfmac"
    )
    _make_sysfs_interface(sys_root, "lo", None, None)
    _make_sysfs_interface(sys_root, "uap0", None, None)
    _make_sysfs_interface(sys_root, "usb0", f"{soc}/3f980000.usb/usb1/1-1/1-1:1.0", "rndis_host")
    # A tethering driver identifies it even where the device path names no USB bus.
    _make_sysfs_interface(sys_root, "ncm0", f"{soc}/gadget.0/ncm", "cdc_ncm")
    runner = FakeRunner()
    runner.set_response(
        "device status",
        0,
        "wlan0:wifi:connected:VibeSensor-AP\nncm0:ethernet:unavailable:--\n"
        "usb0:ethernet:disconnected:--\nuap0:wifi:unmanaged:--\n",
    )
    service = UsbInternetStatusService(runner=runner, sys_class_net=sys_root / "class" / "net")

    snapshot = await service.snapshot()

    inspected = {args[args.index("dev") + 1] for args, _ in runner.calls if args[0] == "ip"}
    activated = [args[-1] for args, _ in runner.calls if args[-3:-1] == ["device", "up"]]
    assert inspected == {"ncm0", "usb0"}
    assert activated and set(activated) <= {"ncm0", "usb0"}
    assert snapshot.interface_name in {"ncm0", "usb0"}


_USB_CONNECTED = "usb0:ethernet:connected:Phone USB\n"
_USB_ADDR = "4: usb0    inet 192.168.42.17/24 brd 192.168.42.255 scope global usb0\n"
_USB_ROUTE = "default via 192.168.42.129 dev usb0 proto dhcp metric 100\n"


@pytest.mark.parametrize(
    ("failing", "expected"),
    [
        (
            "nmcli",
            "Could not query NetworkManager device status "
            "(Error: NetworkManager is not running.). "
            "Auto-activation failed (Error: NetworkManager is not running.).",
        ),
        (
            "addr show dev usb0",
            "USB interface 'usb0' is connected, but IPv4 status could not be read "
            "(Error: NetworkManager is not running.).",
        ),
        (
            "route show default dev usb0",
            "USB interface 'usb0' is connected, but route status could not be read "
            "(Error: NetworkManager is not running.).",
        ),
    ],
)
@pytest.mark.asyncio
async def test_a_failing_probe_is_named_and_the_link_is_not_called_usable(
    tmp_path: Path, failing: str, expected: str
) -> None:
    sys_class_net = tmp_path / "sys" / "class" / "net"
    sys_class_net.mkdir(parents=True)
    _make_usb_interface(sys_class_net, interface_name="usb0", driver_name="rndis_host")
    runner = FakeRunner()
    # The first matching response wins: the failing probe is set first.
    runner.set_response(failing, 8, "", "Error: NetworkManager is not running.\n")
    runner.set_response("device status", 0, _USB_CONNECTED)
    runner.set_response("addr show dev usb0", 0, _USB_ADDR)
    runner.set_response("route show default dev usb0", 0, _USB_ROUTE)
    service = UsbInternetStatusService(runner=runner, sys_class_net=sys_class_net)

    snapshot = await service.snapshot()

    assert snapshot.detected is True
    assert snapshot.usable is False
    assert snapshot.diagnostic == expected
    # Only a link NetworkManager does not report as connected is brought up.
    activated = any(args[-3:-1] == ["device", "up"] for args, _ in runner.calls)
    assert activated is (failing == "nmcli")


@pytest.mark.asyncio
async def test_a_default_route_without_a_gateway_still_makes_the_link_usable(
    tmp_path: Path,
) -> None:
    """Point-to-point tethering routes ``default dev usb0`` with no ``via``."""
    sys_class_net = tmp_path / "sys" / "class" / "net"
    sys_class_net.mkdir(parents=True)
    _make_usb_interface(sys_class_net, interface_name="usb0", driver_name="cdc_ether")
    (sys_class_net / "usb0" / "carrier").write_text("garbled\n", encoding="utf-8")
    runner = FakeRunner()
    runner.set_response("device status", 0, _USB_CONNECTED)
    runner.set_response(
        "addr show dev usb0",
        0,
        _USB_ADDR + "4: usb0    inet 10.0.0.5/8 scope global secondary usb0\n",
    )
    runner.set_response("route show default dev usb0", 0, "default dev usb0 scope link\n")
    service = UsbInternetStatusService(runner=runner, sys_class_net=sys_class_net)

    snapshot = await service.snapshot()

    assert snapshot.usable is True
    assert snapshot.gateway is None
    assert snapshot.ipv4_addresses == ("192.168.42.17/24", "10.0.0.5/8")
    assert snapshot.diagnostic == "USB internet is ready on 'usb0'."
