"""Speed-source updates from several threads."""

from __future__ import annotations

import threading
from threading import RLock
from typing import Unpack, cast

import pytest

from vibesensor.settings.settings_persistence import SettingsPersistence
from vibesensor.settings.speed_source_settings import SpeedSourceSettingsService
from vibesensor.speed.speed_source_config import SpeedSourceChanges, SpeedSourceConfig


class _ContentionLock:
    """The settings' RLock, signalling when another thread has to wait for it."""

    def __init__(self, waiting: threading.Event) -> None:
        self._lock = threading.RLock()
        self._waiting = waiting

    def __enter__(self) -> bool:
        if not self._lock.acquire(blocking=False):
            self._waiting.set()
            self._lock.acquire()
        return True

    def __exit__(self, *_exc: object) -> None:
        self._lock.release()


def test_concurrent_speed_source_updates_keep_both_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pairing an adapter while the user edits the timeout must keep both.

    Each update used to build its whole new config from the stored one before
    taking the settings lock, so the later write dropped the other's change.
    """
    second_done_or_waiting = threading.Event()
    settings = SettingsPersistence()
    settings.lock = cast(RLock, _ContentionLock(second_done_or_waiting))
    service = SpeedSourceSettingsService(settings)

    def edit_timeout() -> None:
        service.update_speed_source(stale_timeout_s=30.0)
        second_done_or_waiting.set()

    second = threading.Thread(target=edit_timeout)
    original_updated = SpeedSourceConfig.updated
    started = False

    def updated(
        config: SpeedSourceConfig, **changes: Unpack[SpeedSourceChanges]
    ) -> SpeedSourceConfig:
        nonlocal started
        result = original_updated(config, **changes)
        if not started:
            # The pairing has read the stored config: the user's edit arrives now.
            started = True
            second.start()
            assert second_done_or_waiting.wait(timeout=10.0)
        return result

    monkeypatch.setattr(SpeedSourceConfig, "updated", updated)
    service.update_speed_source(obd_device_mac="02:00:00:00:00:4D", obd_device_name="OBDLink")
    second.join(timeout=10.0)

    config = service.speed_source_config()
    assert (config.stale_timeout_s, config.obd_device_mac) == (30.0, "02000000004d")
