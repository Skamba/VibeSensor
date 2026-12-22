"""Composition-root coverage: ``build_runtime()`` wires config into the lifecycle runtime."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
import yaml

from vibesensor.app.composition import build_runtime
from vibesensor.app.config_loader import load_config
from vibesensor.clock.boot import current_boot_id
from vibesensor.common.exceptions import UpdateError
from vibesensor.updates.firmware.esp_flash_manager import EspFlashManager
from vibesensor.updates.job import UpdateJob
from vibesensor.updates.manager import UpdateManager
from vibesensor.updates.models import UpdateRequest


def test_build_runtime_projects_config_into_lifecycle_runtime(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.yaml"
    cfg_path.write_text(
        yaml.safe_dump(
            {
                "storage": {"history_db_path": str(tmp_path / "history.db")},
                "udp": {"data_host": "127.0.0.1", "data_port": 9100},
            },
        ),
        encoding="utf-8",
    )
    config = load_config(cfg_path)

    runtime = build_runtime(config)
    lifecycle = runtime.lifecycle
    try:
        assert lifecycle.history_db_path == tmp_path / "history.db"
        assert lifecycle.udp_data_host == "127.0.0.1"
        assert lifecycle.udp_data_port == 9100
        # Lifecycle and HTTP routes must share the same live collaborators.
        assert runtime.web.registry is lifecycle.registry
        assert runtime.web.control_plane is lifecycle.control_plane
        assert runtime.web.processor is lifecycle.processor
        assert runtime.web.run_recorder is lifecycle.run_recorder
        assert runtime.web.ws_broadcaster is lifecycle.ws_broadcaster
        assert runtime.web.health_state is lifecycle.health_state
        assert runtime.web.ingest_diagnostics is lifecycle.ingest_diagnostics
        assert runtime.web.update_manager is lifecycle.update_manager
        assert runtime.web.esp_flash_manager is lifecycle.esp_flash_manager
        # The browser's clock verdict outlives a service restart: it is kept next to the DB.
        runtime.web.browser_clock.report(int(time.time() * 1000))
        if (boot_id := current_boot_id()) is not None:
            state = json.loads((tmp_path / "clock_state.json").read_text(encoding="utf-8"))
            assert state == {"boot_id": boot_id, "browser_agrees": True, "stepped": False}
    finally:
        lifecycle.history_db.close()


def test_build_runtime_keeps_an_update_and_an_esp_flash_apart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg_path = tmp_path / "config.yaml"
    cfg_path.write_text(
        yaml.safe_dump({"storage": {"history_db_path": str(tmp_path / "history.db")}}),
        encoding="utf-8",
    )
    runtime = build_runtime(load_config(cfg_path))
    try:
        # Each refusal happens before its job is created: no event loop or job runs.
        with monkeypatch.context() as patch:
            patch.setattr(UpdateManager, "running", property(lambda _self: True))
            with pytest.raises(UpdateError, match="system update is in progress"):
                runtime.web.esp_flash_manager.start(port=None, auto_detect=True)
        # A successful update's scheduled restart ends this process about 2 s later,
        # which would cancel a flash started in between.
        with monkeypatch.context() as patch:
            patch.setattr(UpdateJob, "restart_scheduled", property(lambda _self: True))
            with pytest.raises(UpdateError, match="restarting the server"):
                runtime.web.esp_flash_manager.start(port=None, auto_detect=True)
        with monkeypatch.context() as patch:
            patch.setattr(EspFlashManager, "running", property(lambda _self: True))
            with pytest.raises(UpdateError, match="ESP flash is in progress"):
                runtime.web.update_manager.start(UpdateRequest("TestNet", "pass1234"))
    finally:
        runtime.lifecycle.history_db.close()
