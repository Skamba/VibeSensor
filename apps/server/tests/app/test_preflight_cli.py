"""CLI coverage for config preflight defaults, argument errors, and validation outcomes."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from vibesensor.cli import preflight


def test_preflight_cli_dump_defaults(monkeypatch, capsys) -> None:
    monkeypatch.setattr(sys, "argv", ["vibesensor-config-preflight", "--dump-defaults"])

    assert preflight.main() == 0

    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert captured.err == ""
    assert payload["server"]["port"] == 80
    assert "processing" not in payload
    assert payload["ap"] == {"ssid": "VibeSensor", "psk": ""}


def test_preflight_cli_requires_config_without_dump_defaults(monkeypatch, capsys) -> None:
    monkeypatch.setattr(sys, "argv", ["vibesensor-config-preflight"])

    with pytest.raises(SystemExit) as excinfo:
        preflight.main()

    assert excinfo.value.code == 2
    assert "config is required unless --dump-defaults is set" in capsys.readouterr().err


def test_preflight_cli_rejects_dump_defaults_with_config(monkeypatch, capsys) -> None:
    monkeypatch.setattr(
        sys,
        "argv",
        ["vibesensor-config-preflight", "--dump-defaults", "apps/server/config.dev.yaml"],
    )

    with pytest.raises(SystemExit) as excinfo:
        preflight.main()

    assert excinfo.value.code == 2
    assert "--dump-defaults and config are mutually exclusive" in capsys.readouterr().err


def test_preflight_cli_prints_resolved_config(monkeypatch, capsys, tmp_path: Path) -> None:
    config_path = tmp_path / "config.yaml"
    config_path.write_text("server:\n  port: 8000\n", encoding="utf-8")
    monkeypatch.setenv("VIBESENSOR_SERVE_STATIC", "0")
    monkeypatch.setenv("VIBESENSOR_REPO_PATH", str(tmp_path / "repo"))
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_test123")
    monkeypatch.setattr(sys, "argv", ["vibesensor-config-preflight", str(config_path)])

    assert preflight.main() == 0

    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert captured.err == ""
    assert payload["config_path"] == str(config_path.resolve())
    assert payload["server"]["port"] == 8000
    assert payload["process_settings"]["serve_static"] is False
    assert payload["process_settings"]["repo_path"] == str(tmp_path / "repo")
    assert payload["process_settings"]["github_token_configured"] is True


def test_preflight_cli_reports_unwritable_history_db_path(
    monkeypatch,
    capsys,
    tmp_path: Path,
) -> None:
    blocked_dir = tmp_path / "blocked"
    blocked_dir.mkdir()
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        "\n".join(
            (
                "storage:",
                "  history_db_path: blocked/history.db",
            )
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("VIBESENSOR_UPDATE_STATE_PATH", str(tmp_path / "update" / "state.json"))
    monkeypatch.setenv("VIBESENSOR_FIRMWARE_CACHE_DIR", str(tmp_path / "firmware"))

    real_access = os.access

    def _mock_access(path: str | os.PathLike[str], mode: int) -> bool:
        if Path(path) == blocked_dir:
            return False
        return real_access(path, mode)

    monkeypatch.setattr(preflight.os, "access", _mock_access)
    monkeypatch.setattr(sys, "argv", ["vibesensor-config-preflight", str(config_path)])

    assert preflight.main() == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "storage.history_db_path is not writable" in captured.err
    assert str(blocked_dir) in captured.err


def test_preflight_cli_reports_unwritable_update_state_path(
    monkeypatch,
    capsys,
    tmp_path: Path,
) -> None:
    blocked_dir = tmp_path / "blocked"
    blocked_dir.mkdir()
    config_path = tmp_path / "config.yaml"
    config_path.write_text("server:\n  port: 8000\n", encoding="utf-8")
    monkeypatch.setenv("VIBESENSOR_UPDATE_STATE_PATH", str(blocked_dir / "state.json"))
    monkeypatch.setenv("VIBESENSOR_FIRMWARE_CACHE_DIR", str(tmp_path / "firmware"))

    real_access = os.access

    def _mock_access(path: str | os.PathLike[str], mode: int) -> bool:
        if Path(path) == blocked_dir:
            return False
        return real_access(path, mode)

    monkeypatch.setattr(preflight.os, "access", _mock_access)
    monkeypatch.setattr(sys, "argv", ["vibesensor-config-preflight", str(config_path)])

    assert preflight.main() == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "process_settings.update_state_path is not writable" in captured.err
    assert str(blocked_dir) in captured.err


def test_preflight_cli_rejects_a_path_that_runs_through_a_file(
    monkeypatch, capsys, tmp_path: Path
) -> None:
    """Missing directories are created later, but never beneath a regular file."""
    blocked = tmp_path / "blocked"
    blocked.write_text("", encoding="utf-8")
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        "storage:\n  history_db_path: blocked/vibesensor/data/history.db\n", encoding="utf-8"
    )
    monkeypatch.setenv("VIBESENSOR_UPDATE_STATE_PATH", str(tmp_path / "update" / "state.json"))
    monkeypatch.setenv("VIBESENSOR_FIRMWARE_CACHE_DIR", str(tmp_path / "firmware"))
    monkeypatch.setattr(sys, "argv", ["vibesensor-config-preflight", str(config_path)])

    assert preflight.main() == 1

    captured = capsys.readouterr()
    assert "storage.history_db_path is not writable" in captured.err
    assert f"{blocked} on the path is a file" in captured.err


def test_preflight_cli_leaves_missing_directories_to_the_installer(
    monkeypatch, capsys, tmp_path: Path
) -> None:
    """install_pi.sh runs preflight as the service user before it creates /var/lib/vibesensor."""
    root_owned = tmp_path / "var-lib"
    root_owned.mkdir()
    real_access = os.access

    def _mock_access(path: str | os.PathLike[str], mode: int) -> bool:
        return False if Path(path) == root_owned else real_access(path, mode)

    monkeypatch.setattr(preflight.os, "access", _mock_access)
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        f"storage:\n  history_db_path: {root_owned}/vibesensor/history.db\n", encoding="utf-8"
    )
    monkeypatch.setenv("VIBESENSOR_UPDATE_STATE_PATH", str(root_owned / "vibesensor" / "s.json"))
    monkeypatch.setenv("VIBESENSOR_FIRMWARE_CACHE_DIR", str(root_owned / "vibesensor" / "fw"))
    monkeypatch.setattr(sys, "argv", ["vibesensor-config-preflight", str(config_path)])

    assert preflight.main() == 0
