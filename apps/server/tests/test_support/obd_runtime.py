"""An ``ObdService`` over a fake adapter, for tests."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from unittest.mock import MagicMock

from vibesensor.domain.speed_source import SpeedSourceKind
from vibesensor.speed.obd.models import ObdDeviceSnapshot
from vibesensor.speed.obd.polling import ObdPidFailureKind, ObdPidRead
from vibesensor.speed.obd.service import ObdService
from vibesensor.speed.speed_source_config import SpeedSourceConfig

OBD_DEVICE = ObdDeviceSnapshot(
    mac_address="02000000004d",
    name="OBDLink MX+",
    paired=True,
    trusted=True,
    connected=False,
    rfcomm_channel=1,
)
OBD_CONFIG = SpeedSourceConfig(
    speed_source=SpeedSourceKind.OBD2,
    stale_timeout_s=5.0,
    obd_device_mac=OBD_DEVICE.mac_address,
    obd_device_name=OBD_DEVICE.name,
    speed_source_chosen=True,
)


class FakeClock:
    def __init__(self, now: float = 0.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@dataclass(slots=True)
class ObdRuntimeParts:
    obd: ObdService
    session: MagicMock
    admin_client: MagicMock


def build_obd_runtime_parts(
    *,
    clock: Callable[[], float],
    config: SpeedSourceConfig = OBD_CONFIG,
    sleep: Callable[[float], Awaitable[object]] | None = None,
) -> ObdRuntimeParts:
    """An OBD service with *config* applied; its adapter answers ``device_info`` and connects."""
    admin_client = MagicMock()
    admin_client.device_info.return_value = OBD_DEVICE
    session = MagicMock()
    obd = ObdService(
        admin_client=admin_client,
        session_factory=lambda: session,
        monotonic=clock,
        **({} if sleep is None else {"sleep": sleep}),
    )
    obd.apply_settings(config)
    return ObdRuntimeParts(obd=obd, session=session, admin_client=admin_client)


def pid_read(
    value: float | None,
    *,
    started_at_s: float,
    duration_s: float = 0.0,
    raw_response: str | None = None,
    failure_kind: ObdPidFailureKind | None = None,
) -> ObdPidRead:
    """One finished PID request."""
    return ObdPidRead(
        value=value,
        started_at_s=started_at_s,
        duration_s=duration_s,
        raw_response=raw_response,
        error=None if failure_kind is None else f"PID request failed: {failure_kind}",
        failure_kind=failure_kind,
    )
