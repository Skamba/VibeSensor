"""Find a USB network uplink (a tethered phone or USB LAN) and say whether it works."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from vibesensor.updates.models import UsbInternetStatus
from vibesensor.updates.nmcli_output import nmcli_terse_fields
from vibesensor.updates.runner import CommandRunner

__all__ = ["UsbInternetStatusService"]

_SYS_CLASS_NET = Path("/sys/class/net")
_USB_NETWORK_DRIVERS = frozenset({"cdc_ether", "cdc_ncm", "ipheth", "rndis_host"})
_ACTIVATION_STATES = frozenset({"disconnected", "unavailable", "unknown"})
_ACTIVATION_WAIT_S = 15


@dataclass(frozen=True, slots=True)
class _UsbLink:
    """What sysfs, NetworkManager and ``ip`` report about one USB network interface."""

    name: str
    driver: str | None
    carrier: str
    state: str = "unknown"
    connection_name: str | None = None
    ipv4_addresses: tuple[str, ...] = ()
    gateway: str | None = None
    has_default_route: bool = False
    nmcli_error: str = ""
    addr_error: str = ""
    route_error: str = ""

    @property
    def usable(self) -> bool:
        return self.state == "connected" and bool(self.ipv4_addresses) and self.has_default_route

    @property
    def may_be_activated(self) -> bool:
        return not self.usable and self.state in _ACTIVATION_STATES and self.carrier != "0"

    def diagnostic(self) -> str:
        if self.nmcli_error:
            return f"Could not query NetworkManager device status ({self.nmcli_error})."
        link = f"USB interface '{self.name}' is"
        if self.state != "connected":
            if self.carrier == "0":
                return (
                    f"{link} detected, but link carrier is off. "
                    "Enable USB tethering/personal hotspot and trust this Pi on the phone."
                )
            return f"{link} detected, but NetworkManager reports state '{self.state}'."
        if self.addr_error:
            return f"{link} connected, but IPv4 status could not be read ({self.addr_error})."
        if not self.ipv4_addresses:
            return f"{link} connected, but no IPv4 address is assigned yet."
        if self.route_error:
            return f"{link} connected, but route status could not be read ({self.route_error})."
        if not self.has_default_route:
            return f"{link} connected, but no default IPv4 route is active."
        return f"USB internet is ready on '{self.name}'."

    def to_status(self, activation_note: str) -> UsbInternetStatus:
        return UsbInternetStatus(
            detected=True,
            usable=self.usable,
            interface_name=self.name,
            connection_name=self.connection_name,
            driver=self.driver,
            ipv4_addresses=self.ipv4_addresses,
            gateway=self.gateway,
            has_default_route=self.has_default_route,
            diagnostic=self.diagnostic() + ("" if self.usable else activation_note),
        )


class UsbInternetStatusService:
    """Report the best USB uplink, optionally bringing it up first."""

    __slots__ = ("_runner", "_sys_class_net")

    def __init__(self, *, runner: CommandRunner, sys_class_net: Path = _SYS_CLASS_NET) -> None:
        self._runner = runner
        self._sys_class_net = sys_class_net

    async def snapshot(self, *, activate: bool = False) -> UsbInternetStatus:
        best = await self._best_link()
        missing = "No USB network interface is currently detected."
        activation_note = ""
        if best is not None and activate and best.may_be_activated:
            _, error = await self._output(
                ["nmcli", "--wait", str(_ACTIVATION_WAIT_S), "device", "up", best.name],
                timeout=_ACTIVATION_WAIT_S + 5,
                privileged=True,
            )
            if error:
                activation_note = f" Auto-activation failed ({error})."
            best = await self._best_link()
            missing = "USB network interface disappeared while attempting activation."
        if best is None:
            return UsbInternetStatus(
                detected=False, usable=False, diagnostic=missing + activation_note
            )
        return best.to_status(activation_note)

    async def _best_link(self) -> _UsbLink | None:
        names = self._usb_interfaces()
        if not names:
            return None
        devices, nmcli_error = await self._output(
            ["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device", "status"]
        )
        links = [await self._inspect(name, devices, nmcli_error) for name in names]
        return max(
            links,
            key=lambda link: (link.usable, link.state == "connected", link.driver == "ipheth"),
        )

    async def _inspect(self, name: str, devices: str, nmcli_error: str) -> _UsbLink:
        state, connection_name = _device_state(devices, name)
        addresses, addr_error = await self._output(
            ["ip", "-4", "-o", "addr", "show", "dev", name, "scope", "global"]
        )
        route, route_error = await self._output(
            ["ip", "-4", "route", "show", "default", "dev", name]
        )
        default_route = next(
            (line for line in route.splitlines() if line.strip().startswith("default")), None
        )
        return _UsbLink(
            name=name,
            driver=self._driver(name),
            carrier=self._carrier(name),
            state=state,
            connection_name=connection_name,
            ipv4_addresses=tuple(_values_after(addresses, "inet")),
            gateway=next(iter(_values_after(default_route or "", "via")), None),
            has_default_route=default_route is not None,
            nmcli_error=nmcli_error,
            addr_error=addr_error,
            route_error=route_error,
        )

    async def _output(
        self, args: list[str], *, timeout: float = 10, privileged: bool = False
    ) -> tuple[str, str]:
        """Run *args*; return its output and "", or "" and why it failed."""
        rc, stdout, stderr = await self._runner.run(args, timeout=timeout, privileged=privileged)
        if rc == 0:
            return stdout, ""
        return "", (stderr or stdout or f"exit {rc}").strip()

    # -- sysfs -------------------------------------------------------------

    def _usb_interfaces(self) -> list[str]:
        try:
            names = sorted(entry.name for entry in self._sys_class_net.iterdir())
        except OSError:
            return []
        return [
            name
            for name in names
            if "/usb" in str((self._sys_class_net / name / "device").resolve())
            or self._driver(name) in _USB_NETWORK_DRIVERS
        ]

    def _driver(self, name: str) -> str | None:
        link = self._sys_class_net / name / "device" / "driver"
        return link.resolve().name if link.exists() else None

    def _carrier(self, name: str) -> str:
        """``"1"``, ``"0"``, or "" when the kernel cannot say (the interface is down)."""
        try:
            return (self._sys_class_net / name / "carrier").read_text(encoding="utf-8").strip()
        except OSError:
            return ""


def _device_state(device_status: str, name: str) -> tuple[str, str | None]:
    """Return *name*'s state and connection from ``nmcli -t`` device status output."""
    for line in device_status.splitlines():
        fields = nmcli_terse_fields(line.strip())
        if len(fields) == 4 and fields[0] == name:
            return fields[2] or "unknown", None if fields[3] in ("", "--") else fields[3]
    return "unknown", None


def _values_after(text: str, keyword: str) -> list[str]:
    words = text.split()
    return [value for word, value in zip(words, words[1:], strict=False) if word == keyword]
