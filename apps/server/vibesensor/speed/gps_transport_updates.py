"""GPS transport ingest and snapshot-update policy."""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import TYPE_CHECKING

from vibesensor.common.type_checks import NUMERIC_TYPES
from vibesensor.speed.gpsd_message_handler import GpsdReceivers, NormalizedTpvData
from vibesensor.speed.speed_validation import evaluate_speed_sample, is_speed_plausible
from vibesensor.speed.timed_observation import append_timed_observation

if TYPE_CHECKING:
    from vibesensor.speed.gps_transport import GPSTransportSnapshot, GPSTransportState

MonotonicReader = Callable[[], float]


def normalize_optional_float(value: object) -> float | None:
    """Normalize arbitrary numeric input to a finite float or ``None``."""
    if value is None or isinstance(value, bool) or not isinstance(value, NUMERIC_TYPES):
        return None
    numeric_value = float(value)
    return numeric_value if math.isfinite(numeric_value) else None


def normalize_speed_snapshot(
    value: tuple[float | None, float | None],
) -> tuple[float | None, float | None]:
    """Normalize the speed/timestamp pair stored on the transport snapshot."""
    speed, timestamp = value
    return (
        normalize_optional_float(speed),
        normalize_optional_float(timestamp),
    )


def evaluate_snapshot_speed_sample(
    snapshot: GPSTransportSnapshot,
    speed_mps: float,
) -> tuple[bool, int]:
    """Evaluate one speed sample against the current transport snapshot."""
    verdict = evaluate_speed_sample(
        speed_mps,
        snapshot.speed_snapshot[0],
        snapshot.zero_speed_streak,
    )
    return verdict.accepted, verdict.zero_speed_streak


def apply_tpv(
    state: GPSTransportState,
    tpv: NormalizedTpvData,
    *,
    monotonic: MonotonicReader,
) -> None:
    """Apply normalized TPV data to the transport snapshot."""
    snapshot = state.snapshot()
    speed_snapshot = snapshot.speed_snapshot
    zero_speed_streak = snapshot.zero_speed_streak

    if isinstance(tpv.mode, int) and tpv.mode >= 2 and tpv.speed is not None:
        if is_speed_plausible(tpv.speed):
            accepted, zero_speed_streak = evaluate_snapshot_speed_sample(snapshot, tpv.speed)
            observed_at = monotonic()
            if accepted:
                speed_snapshot = (tpv.speed, observed_at)
            # The history the recording aligns to keeps every fix, a first 0.0 too:
            # only the live speed waits for a drop to zero to be confirmed, so a run
            # records a real stop from its first fix instead of a gap there.
            speed_history = append_timed_observation(
                snapshot.speed_history,
                value=tpv.speed,
                monotonic_s=observed_at,
                now_s=observed_at,
            )
        else:
            zero_speed_streak = 0
            speed_history = snapshot.speed_history
    else:
        zero_speed_streak = 0
        speed_history = snapshot.speed_history

    device_info = tpv.device if tpv.device else snapshot.device_info
    receivers = snapshot.receivers
    if tpv.device and tpv.device not in receivers:
        receivers = (*receivers, tpv.device)
    state._replace_transport(
        receivers=receivers,
        fix_wait_since_mono_s=_fix_wait_since(
            snapshot.fix_wait_since_mono_s,
            receiver_present=device_info is not None,
            fix_mode=tpv.mode,
            now_s=monotonic(),
        ),
        last_fix_mode=tpv.mode,
        last_epx_m=tpv.epx,
        last_epy_m=tpv.epy,
        last_epv_m=tpv.epv,
        speed_snapshot=speed_snapshot,
        speed_history=speed_history,
        zero_speed_streak=zero_speed_streak,
        device_info=device_info,
    )


def _fix_wait_since(
    since_s: float | None,
    *,
    receiver_present: bool,
    fix_mode: int | None,
    now_s: float,
) -> float | None:
    """When the receiver started waiting for a fix: kept while it waits, cleared by a fix."""
    if not receiver_present or (isinstance(fix_mode, int) and fix_mode >= 2):
        return None
    return now_s if since_s is None else since_s


def apply_receivers(
    state: GPSTransportState,
    message: GpsdReceivers,
    *,
    monotonic: MonotonicReader,
) -> None:
    """Track which receivers gpsd has, from its DEVICES list or a DEVICE change."""
    snapshot = state.snapshot()
    kept = () if message.replaces_all else snapshot.receivers
    receivers = tuple(path for path in kept if path not in message.removed)
    receivers += tuple(path for path in message.added if path not in receivers)
    device_info: str | None = snapshot.device_info
    if device_info not in receivers:
        device_info = receivers[0] if receivers else None
    changes: dict[str, object] = {
        "receivers": receivers,
        "device_info": device_info,
        "fix_wait_since_mono_s": _fix_wait_since(
            snapshot.fix_wait_since_mono_s,
            receiver_present=device_info is not None,
            fix_mode=snapshot.last_fix_mode,
            now_s=monotonic(),
        ),
    }
    if device_info is None:
        # The receiver was unplugged: its last fix no longer describes anything.
        changes.update(last_fix_mode=None, last_epx_m=None, last_epy_m=None, last_epv_m=None)
    state._replace_transport(**changes)
