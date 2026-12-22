"""Config-loader coverage for deep merge, path resolution, and legacy-key tolerance."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from vibesensor.app.config_loader import SERVER_DIR, load_config
from vibesensor.app.config_schema import AppConfig, RecordingConfig


def _write_config(path: Path, payload: dict[str, object]) -> None:
    path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")


def _write_and_load(path: Path, payload: dict[str, object]) -> AppConfig:
    """Write YAML payload and return loaded config."""
    _write_config(path, payload)
    return load_config(path)


@pytest.fixture
def cfg_path(tmp_path: Path) -> Path:
    """Shared config file path for write/load tests."""
    return tmp_path / "config.yaml"


def test_history_db_resolves_relative_to_config_and_app_log_follows_data_dir(
    cfg_path: Path,
) -> None:
    cfg = _write_and_load(
        cfg_path,
        {
            "storage": {
                "history_db_path": "db/history.db",
                "app_log_path": "logs/app.log",
            }
        },
    )

    assert cfg.storage.history_db_path == cfg_path.parent / "db/history.db"
    assert cfg.storage.app_log_path == cfg_path.parent / "db/logs/app.log"


def test_default_app_log_lives_in_data_dir_not_config_dir(tmp_path: Path) -> None:
    """Pi layout: read-only /etc config, absolute data dir; the log must not land in /etc."""
    etc_config = tmp_path / "etc" / "config.yaml"
    etc_config.parent.mkdir()
    data_dir = tmp_path / "var-lib"

    cfg = _write_and_load(
        etc_config, {"storage": {"history_db_path": str(data_dir / "history.db")}}
    )

    assert cfg.storage.app_log_path == data_dir / "app.log"


def test_app_log_path_null_disables_file_logging(cfg_path: Path) -> None:
    cfg = _write_and_load(cfg_path, {"storage": {"app_log_path": None}})
    assert cfg.storage.app_log_path is None


def test_load_config_preserves_parent_traversal_relative_to_config(tmp_path: Path) -> None:
    config_path = tmp_path / "configs" / "dev" / "config.yaml"
    config_path.parent.mkdir(parents=True)
    _write_config(config_path, {"storage": {"history_db_path": "../shared/history.db"}})

    result = load_config(config_path)

    assert (
        result.storage.history_db_path.resolve()
        == (tmp_path / "configs" / "shared" / "history.db").resolve()
    )


def test_load_config_uses_real_config_parent_for_symlinks(tmp_path: Path) -> None:
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    real_config = real_dir / "config.yaml"
    _write_config(real_config, {"storage": {"history_db_path": "data/history.db"}})
    link_dir = tmp_path / "linked"
    link_dir.mkdir()
    symlink_path = link_dir / "config.yaml"
    symlink_path.symlink_to(real_config)

    result = load_config(symlink_path)

    assert result.storage.history_db_path.resolve() == (real_dir / "data/history.db").resolve()


def test_load_config_missing_explicit_file_raises_file_not_found(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="Explicitly specified config file does not exist"):
        load_config(tmp_path / "missing.yaml")


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("server: [\n", "contains invalid YAML"),
        ("- item1\n- item2\n", "must contain a YAML object"),
    ],
)
def test_a_file_that_is_not_a_yaml_object_is_rejected(
    cfg_path: Path, text: str, message: str
) -> None:
    cfg_path.write_text(text, encoding="utf-8")

    with pytest.raises(ValueError, match=message):
        load_config(cfg_path)


def test_load_config_null_section_keeps_defaults_and_logs_warning(
    cfg_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _write_config(cfg_path, {"ap": None})

    with caplog.at_level("WARNING", logger="vibesensor.common.json_utils"):
        result = load_config(cfg_path)

    assert result.ap.ssid == "VibeSensor"
    assert "keeping default section" in caplog.text


def test_legacy_device_config_with_removed_keys_still_loads(
    cfg_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Device configs written by older releases keep loading; removed knobs are ignored.

    The operator has added the ``storage`` section next to the old ``logging`` one,
    which this release ignores (see the renamed-section tests below).
    """
    legacy = {
        "ap": {
            "ssid": "Workshop",
            "psk": "secret-psk",
            "ip": "10.9.0.1/24",
            "channel": 11,
            "ifname": "wlan1",
            "con_name": "Old-AP",
            "self_heal": {
                "enabled": False,
                "diagnostics_lookback_minutes": 9,
                "min_restart_interval_seconds": 60,
                "state_file": "state/self-heal.json",
            },
        },
        "udp": {"data_port": 9100, "data_queue_maxsize": 2048},
        "processing": {
            "sample_rate_hz": 1600,
            "waveform_seconds": 4,
            "sensor_live_ttl_seconds": 5,
            "sensor_ttl_seconds": 60,
            "accel_scale_g_per_lsb": None,
        },
        "storage": {"history_db_path": "db/history.db"},
        "logging": {
            "history_db_path": "db/old-history.db",
            "metrics_log_hz": 2,
            "no_data_timeout_s": 30,
            "persist_history_db": True,
            "run_retention_days": 30,
            "raw_capture_retention_days": 7,
            "shutdown_analysis_timeout_s": 10,
        },
        "gps": {"gps_enabled": False, "gpsd_host": "127.0.0.1", "gpsd_port": 2950},
        "tracing": {"enabled": True, "output_path": "data/traces.jsonl"},
    }

    with caplog.at_level("WARNING", logger="vibesensor.app.settings"):
        cfg = _write_and_load(cfg_path, legacy)

    assert cfg.ap.ssid == "Workshop"
    assert cfg.ap.psk == "secret-psk"
    assert cfg.udp.data_port == 9100
    assert cfg.storage.history_db_path == cfg_path.parent / "db/history.db"
    assert cfg.gps.gps_enabled is False
    assert cfg.gps.gpsd_port == 2950
    warned = caplog.text
    for key in (
        "ap.ip",
        "ap.self_heal",
        "udp.data_queue_maxsize",
        "processing",
        "logging",
        "gps.gpsd_host",
        "tracing",
    ):
        assert f"Ignoring unsupported config key {key}\n" in warned + "\n"


def test_config_that_still_names_the_storage_section_logging_is_rejected(cfg_path: Path) -> None:
    """Ignoring it would quietly open a new, empty history DB at the default path."""
    _write_config(cfg_path, {"logging": {"history_db_path": "/var/lib/vibesensor/history.db"}})

    with pytest.raises(ValueError, match="config section 'logging' is now called 'storage'"):
        load_config(cfg_path)


def test_config_with_both_section_names_reads_storage(
    cfg_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """One file can serve this release (``storage``) and an older one (``logging``)."""
    with caplog.at_level("WARNING", logger="vibesensor.app.settings"):
        cfg = _write_and_load(
            cfg_path,
            {
                "logging": {"history_db_path": "/old/history.db"},
                "storage": {"history_db_path": "/new/history.db"},
            },
        )

    assert cfg.storage.history_db_path == Path("/new/history.db")
    assert "Ignoring unsupported config key logging" in caplog.text


def test_base_dev_and_docker_configs_capture_intended_runtime_invariants(tmp_path: Path) -> None:
    base_cfg = _write_and_load(tmp_path / "config.yaml", {})
    dev_cfg = load_config(SERVER_DIR / "config.dev.yaml")
    docker_cfg = load_config(SERVER_DIR / "config.docker.yaml")
    pi_cfg = load_config(SERVER_DIR / "config.pi.yaml")

    assert base_cfg.server.host == dev_cfg.server.host == docker_cfg.server.host
    assert base_cfg.server.port == 80
    assert dev_cfg.server.port == docker_cfg.server.port == 8000
    assert base_cfg.udp == dev_cfg.udp == docker_cfg.udp
    assert base_cfg.gps.gps_enabled is True
    assert dev_cfg.gps.gps_enabled is False
    assert docker_cfg.gps.gps_enabled is False
    assert pi_cfg.storage.history_db_path == Path("/var/lib/vibesensor/history.db")
    # Every deployment caps a recording at 30 minutes.
    assert (
        base_cfg.recording.max_duration_s
        == dev_cfg.recording.max_duration_s
        == docker_cfg.recording.max_duration_s
        == pi_cfg.recording.max_duration_s
        == 30 * 60
    )


def test_recording_cap_override_must_be_positive(cfg_path: Path) -> None:
    assert _write_and_load(cfg_path, {"recording": {"max_duration_s": 20}}).recording == (
        RecordingConfig(max_duration_s=20.0)
    )
    for invalid in (0, -5, "long", True, float("inf"), float("nan")):
        _write_config(cfg_path, {"recording": {"max_duration_s": invalid}})
        with pytest.raises(ValueError, match="recording.max_duration_s must be a positive"):
            load_config(cfg_path)


_PORT_KEYS = [("server", "port"), ("udp", "data_port"), ("udp", "control_port")]


@pytest.mark.parametrize(("section", "key"), _PORT_KEYS)
@pytest.mark.parametrize("port", [1, 65535])
def test_the_whole_port_range_is_accepted(
    cfg_path: Path, section: str, key: str, port: int
) -> None:
    cfg = _write_and_load(cfg_path, {section: {key: port}})
    assert getattr(getattr(cfg, section), key) == port


@pytest.mark.parametrize(("section", "key"), _PORT_KEYS)
@pytest.mark.parametrize("port", [0, -1, 65536])
def test_a_port_outside_the_range_is_rejected(
    cfg_path: Path, section: str, key: str, port: int
) -> None:
    _write_config(cfg_path, {section: {key: port}})
    with pytest.raises(ValueError, match=f"{section}.{key} must be 1-65535"):
        load_config(cfg_path)


# --- values YAML can spell that must not change meaning ---


@pytest.mark.parametrize(
    ("section", "key"),
    [
        ("ap", "ssid"),
        ("ap", "psk"),
        ("server", "host"),
        ("udp", "data_host"),
        ("storage", "history_db_path"),
    ],
)
def test_an_empty_string_setting_is_rejected_not_read_as_none(
    cfg_path: Path, section: str, key: str
) -> None:
    # 'psk:' with nothing after it is YAML null; str() made it the 4-character
    # hotspot password "None", which is also flashed to the sensors.
    _write_config(cfg_path, {section: {key: None}})
    with pytest.raises(ValueError, match=f"{section}.{key} must be a string"):
        load_config(cfg_path)


@pytest.mark.parametrize("flag", ["false", "off", "no", 0])
def test_gps_enabled_must_be_a_yaml_boolean(cfg_path: Path, flag: object) -> None:
    # bool("false") is True: a quoted 'false' would have kept GPS on.
    _write_config(cfg_path, {"gps": {"gps_enabled": flag}})
    with pytest.raises(ValueError, match="gps.gps_enabled must be true or false"):
        load_config(cfg_path)


@pytest.mark.parametrize("port", [float("inf"), float("nan"), 8000.5])
def test_a_port_that_is_not_a_whole_number_is_rejected(cfg_path: Path, port: float) -> None:
    _write_config(cfg_path, {"server": {"port": port}})
    with pytest.raises(ValueError, match="server.port must be an integer-like value"):
        load_config(cfg_path)
