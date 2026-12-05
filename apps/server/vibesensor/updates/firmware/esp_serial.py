"""Serial port discovery and selection helpers for ESP flashing."""

from __future__ import annotations

import logging

from vibesensor.updates.firmware.esp_flash_types import SerialPortInfo, SerialPortProvider

LOGGER = logging.getLogger(__name__)

__all__ = ["GPSD_USB_IDS", "PyserialPortProvider", "resolve_selected_port"]

GPSD_USB_IDS: frozenset[tuple[int, int]] = frozenset(
    {
        (0x067B, 0x2303),  # Prolific PL2303
        (0x10C4, 0xEA60),  # Silicon Labs CP210x
        (0x10C4, 0xEA71),  # Silicon Labs CP210x
    }
)
"""USB ``(vid, pid)`` pairs ``systemd/61-vibesensor-gps.rules`` hands to gpsd.

Auto-detect never picks such a port: it is a GPS receiver, and an esptool
erase on it would only fail and disturb gpsd. Selecting the port explicitly
still flashes it.
"""


class PyserialPortProvider(SerialPortProvider):
    """List serial ports using pyserial when available."""

    async def list_ports(self) -> list[SerialPortInfo]:
        try:
            from serial.tools import list_ports as serial_list_ports  # type: ignore[import-untyped]

            ports: list[SerialPortInfo] = []
            for row in serial_list_ports.comports():
                port = str(getattr(row, "device", "") or "").strip()
                if not port:
                    continue
                ports.append(
                    SerialPortInfo(
                        port=port,
                        description=str(getattr(row, "description", "") or ""),
                        vid=getattr(row, "vid", None),
                        pid=getattr(row, "pid", None),
                        serial_number=str(getattr(row, "serial_number", "") or "") or None,
                    ),
                )
            return ports
        except (ImportError, OSError):
            LOGGER.warning("Serial port enumeration failed; returning empty list.", exc_info=True)
            return []


def resolve_selected_port(configured: str | None, ports: list[SerialPortInfo]) -> str:
    """Choose a usable serial port or raise an actionable error."""

    if configured:
        if any(port.port == configured for port in ports):
            return configured
        raise ValueError(
            f"Selected serial port {configured} not found. Check cable/permissions and retry.",
        )
    # An ESP board connects over USB. The Pi's own UART (pyserial lists
    # /dev/ttyAMA*, without USB ids) is never a sensor, so it is never picked,
    # and neither is a USB chip gpsd owns.
    usb = [port for port in ports if port.vid is not None or "usb" in port.description.lower()]
    gps = [port for port in usb if (port.vid, port.pid) in GPSD_USB_IDS]
    usb_like = [port for port in usb if (port.vid, port.pid) not in GPSD_USB_IDS]
    if not usb_like:
        gps_note = (
            f" Left to gpsd as a USB GPS receiver: {', '.join(port.port for port in gps)};"
            " select the port explicitly to flash it anyway."
            if gps
            else ""
        )
        raise ValueError(
            "No ESP board detected on a USB serial port. Connect your ESP board and retry."
            + gps_note,
        )
    if len(usb_like) == 1:
        return usb_like[0].port
    raise ValueError("Multiple serial ports detected. Select the ESP port explicitly.")
