from __future__ import annotations

import hashlib
import importlib
import json
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest
import yaml
from _paths import SERVER_ROOT

from vibesensor.updates.releases import release_validation
from vibesensor.updates.releases.release_validation import (
    build_release_smoke_config,
    run_server_smoke,
    validate_firmware_dist,
    validate_packaged_static_assets,
    validate_release_wheel_metadata,
)

_BLOCKED_RELEASE_VALIDATION_OPTIONAL_DEPS = ("httpx", "msgspec", "pydantic")


def _firmware_manifest(
    *,
    name: str | None = "m5stack_atom",
    segments: list[dict[str, str]] | None = None,
) -> dict[str, object]:
    environment: dict[str, object] = {
        "chip": "esp32",
        "firmware_version": "fw-20261005.1200+0123456789ab",
    }
    if name is not None:
        environment["name"] = name
    environment["segments"] = segments if segments is not None else []
    return {"generated_from": "deadbeef", "environments": [environment]}


def _firmware_segment(*, sha256: str | None = None) -> dict[str, str]:
    return {
        "file": "m5stack_atom/firmware.bin",
        "offset": "0x10000",
        "sha256": sha256 if sha256 is not None else hashlib.sha256(b"firmware").hexdigest(),
    }


def _write_firmware_dist(
    tmp_path: Path,
    *,
    manifest: dict[str, object],
    firmware_bytes: bytes | None = b"firmware",
) -> Path:
    dist_dir = tmp_path / "dist"
    env_dir = dist_dir / "m5stack_atom"
    env_dir.mkdir(parents=True)
    if firmware_bytes is not None:
        (env_dir / "firmware.bin").write_bytes(firmware_bytes)
    (dist_dir / "flash.json").write_text(json.dumps(manifest), encoding="utf-8")
    return dist_dir


def test_build_release_smoke_config_rewrites_runtime_paths(tmp_path: Path) -> None:
    config_path = build_release_smoke_config(
        SERVER_ROOT / "config.dev.yaml",
        tmp_path,
        host="127.0.0.1",
        port=18080,
    )
    data = yaml.safe_load(config_path.read_text(encoding="utf-8"))

    assert data["server"] == {"port": 18080, "host": "127.0.0.1"}
    assert data["udp"] == {
        "data_host": "127.0.0.1",
        "data_port": 19080,
        "control_host": "127.0.0.1",
        "control_port": 19081,
    }
    assert data["gps"]["gps_enabled"] is False
    assert data["storage"]["history_db_path"].endswith("history.db")
    assert data["storage"]["app_log_path"].endswith("app.log")
    assert str(tmp_path) in data["storage"]["history_db_path"]


def test_validate_firmware_dist_accepts_generated_manifest(tmp_path: Path) -> None:
    dist_dir = _write_firmware_dist(
        tmp_path,
        manifest=_firmware_manifest(segments=[_firmware_segment()]),
    )

    assert validate_firmware_dist(dist_dir) == []


def test_validate_firmware_dist_reports_missing_firmware_bin(tmp_path: Path) -> None:
    dist_dir = _write_firmware_dist(
        tmp_path,
        manifest=_firmware_manifest(),
        firmware_bytes=None,
    )

    errors = validate_firmware_dist(dist_dir)
    assert any("must contain at least one segment" in error for error in errors)


def test_validate_firmware_dist_reports_invalid_manifest_json(tmp_path: Path) -> None:
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir(parents=True)
    (dist_dir / "flash.json").write_text("{not-json", encoding="utf-8")

    errors = validate_firmware_dist(dist_dir)

    assert any("Invalid firmware manifest JSON" in error for error in errors)


def test_validate_firmware_dist_reports_missing_environment_name(tmp_path: Path) -> None:
    dist_dir = _write_firmware_dist(
        tmp_path,
        manifest=_firmware_manifest(name=None, segments=[_firmware_segment()]),
    )

    errors = validate_firmware_dist(dist_dir)

    assert "environments[0].name must be a non-empty string" in errors


def test_validate_firmware_dist_requires_the_sensor_build(tmp_path: Path) -> None:
    dist_dir = _write_firmware_dist(
        tmp_path,
        manifest=_firmware_manifest(segments=[_firmware_segment()]),
    )
    manifest_path = dist_dir / "flash.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["environments"][0]["name"] = "esp32-c3-devkitm-1"
    del manifest["environments"][0]["chip"]
    # A server-release stamp, as firmware built before build identities reported.
    manifest["environments"][0]["firmware_version"] = "2026.10.4.36+444e90c6c19d"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    errors = validate_firmware_dist(dist_dir)

    assert "environments[0].chip must name the esptool chip" in errors
    assert (
        "environments[0].firmware_version must be the build identity the image reports "
        "(fw-<date>+<digest>)"
    ) in errors
    assert any("no 'm5stack_atom' environment" in error for error in errors)


def test_validate_firmware_dist_reports_checksum_mismatch(tmp_path: Path) -> None:
    dist_dir = _write_firmware_dist(
        tmp_path,
        manifest=_firmware_manifest(segments=[_firmware_segment(sha256="0" * 64)]),
    )

    errors = validate_firmware_dist(dist_dir)

    assert any("sha256 mismatch for m5stack_atom/firmware.bin" in error for error in errors)


@pytest.mark.parametrize(
    ("changes", "error"),
    [
        pytest.param(
            {"offset": "0xZZ"}, "environments[0].segments[0].offset must be a hex string", id="hex"
        ),
        pytest.param(
            {"file": "../firmware.bin"},
            "environments[0].segments[0].file must be inside the dist directory",
            id="outside",
        ),
        pytest.param(
            {"file": "/etc/hostname"},
            "environments[0].segments[0].file must be inside the dist directory",
            id="absolute",
        ),
    ],
)
def test_validate_firmware_dist_rejects_a_segment_the_pi_would_refuse(
    tmp_path: Path, changes: dict[str, str], error: str
) -> None:
    """The release gate passed bundles the Pi's bundle check then rejects."""
    segment = _firmware_segment() | changes
    dist_dir = _write_firmware_dist(tmp_path, manifest=_firmware_manifest(segments=[segment]))
    (tmp_path / "firmware.bin").write_bytes(b"firmware")

    assert error in validate_firmware_dist(dist_dir)


def _build_fake_release_wheel(
    path: Path,
    *,
    version: str,
    name: str = "vibesensor",
    requires_python: str = "",
    requires_dist: tuple[str, ...] = (),
) -> None:
    import zipfile

    dist_info = f"vibesensor-{version}.dist-info"
    metadata_lines = [
        "Metadata-Version: 2.1",
        f"Name: {name}",
        f"Version: {version}",
    ]
    if requires_python:
        metadata_lines.append(f"Requires-Python: {requires_python}")
    metadata_lines.extend(f"Requires-Dist: {entry}" for entry in requires_dist)
    with zipfile.ZipFile(path, "w") as wheel_zip:
        wheel_zip.writestr("vibesensor/__init__.py", f"__version__ = '{version}'\n")
        wheel_zip.writestr(f"{dist_info}/METADATA", "\n".join(metadata_lines) + "\n")
        wheel_zip.writestr(f"{dist_info}/WHEEL", "Wheel-Version: 1.0\nTag: py3-none-any\n")


def test_validate_release_wheel_metadata_accepts_matching_wheel(tmp_path: Path) -> None:
    wheel_path = tmp_path / "vibesensor-2025.6.15-py3-none-any.whl"
    _build_fake_release_wheel(
        wheel_path,
        version="2025.6.15",
        requires_python=">=3.13",
        requires_dist=("packaging>=24,<27",),
    )

    assert (
        validate_release_wheel_metadata(
            wheel_path,
            expected_version="2025.6.15",
        )
        == []
    )


def test_validate_release_wheel_metadata_rejects_version_mismatch(tmp_path: Path) -> None:
    wheel_path = tmp_path / "vibesensor-2025.6.15-py3-none-any.whl"
    _build_fake_release_wheel(wheel_path, version="2025.6.14")

    errors = validate_release_wheel_metadata(
        wheel_path,
        expected_version="2025.6.15",
    )

    assert any("does not match expected '2025.6.15'" in error for error in errors)


def test_release_validation_cli_validate_wheel_metadata_does_not_require_optional_deps(
    tmp_path: Path,
) -> None:
    wheel_path = tmp_path / "vibesensor-2025.6.15-py3-none-any.whl"
    _build_fake_release_wheel(wheel_path, version="2025.6.15")
    script = textwrap.dedent(
        f"""
        import importlib.abc
        import runpy
        import sys

        class _BlockOptionalDeps(importlib.abc.MetaPathFinder):
            def find_spec(self, fullname, path=None, target=None):
                blocked = {_BLOCKED_RELEASE_VALIDATION_OPTIONAL_DEPS!r}
                if fullname in blocked or any(fullname.startswith(name + ".") for name in blocked):
                    raise ModuleNotFoundError(f"No module named '{{fullname}}'")
                return None

        sys.meta_path.insert(0, _BlockOptionalDeps())
        sys.argv = [
            "vibesensor.updates.releases.release_validation",
            "validate-wheel-metadata",
            "--wheel-path",
            {str(wheel_path)!r},
            "--expected-version",
            "2025.6.15",
        ]
        runpy.run_module(
            "vibesensor.updates.releases.release_validation",
            run_name="__main__",
        )
        """,
    )
    env = os.environ.copy()
    env["PYTHONPATH"] = str(SERVER_ROOT)
    result = subprocess.run(
        [sys.executable, "-c", script],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )

    assert result.returncode == 0, result.stderr
    assert "Validated release wheel metadata" in result.stdout


def test_release_validation_cli_validate_firmware_manifest_does_not_require_optional_deps(
    tmp_path: Path,
) -> None:
    dist_dir = tmp_path / "dist"
    env_dir = dist_dir / "m5stack_atom"
    env_dir.mkdir(parents=True)
    firmware_bin = env_dir / "firmware.bin"
    firmware_bin.write_bytes(b"firmware")
    (dist_dir / "flash.json").write_text(
        json.dumps(
            {
                "generated_from": "deadbeef",
                "environments": [
                    {
                        "name": "m5stack_atom",
                        "chip": "esp32",
                        "firmware_version": "fw-20261005.1200+0123456789ab",
                        "segments": [
                            {
                                "file": "m5stack_atom/firmware.bin",
                                "offset": "0x10000",
                                "sha256": hashlib.sha256(b"firmware").hexdigest(),
                            },
                        ],
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    script = textwrap.dedent(
        f"""
        import importlib.abc
        import runpy
        import sys

        class _BlockOptionalDeps(importlib.abc.MetaPathFinder):
            def find_spec(self, fullname, path=None, target=None):
                blocked = {_BLOCKED_RELEASE_VALIDATION_OPTIONAL_DEPS!r}
                if fullname in blocked or any(fullname.startswith(name + ".") for name in blocked):
                    raise ModuleNotFoundError(f"No module named '{{fullname}}'")
                return None

        sys.meta_path.insert(0, _BlockOptionalDeps())
        sys.argv = [
            "vibesensor.updates.releases.release_validation",
            "validate-firmware-manifest",
            "--dist-dir",
            {str(dist_dir)!r},
        ]
        runpy.run_module(
            "vibesensor.updates.releases.release_validation",
            run_name="__main__",
        )
        """,
    )
    env = os.environ.copy()
    env["PYTHONPATH"] = str(SERVER_ROOT)
    result = subprocess.run(
        [sys.executable, "-c", script],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )

    assert result.returncode == 0, result.stderr
    assert "Validated firmware manifest" in result.stdout


def _patch_release_smoke_process(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    recorded: dict[str, object],
) -> None:
    monkeypatch.setattr(release_validation, "_RELEASE_SMOKE_RETRY_WAIT_S", 0.0)

    class FakeProcess:
        def poll(self):
            return None

        def terminate(self) -> None:
            recorded["terminated"] = True

        def wait(self, timeout: float | None = None) -> int:
            recorded["wait_timeout"] = timeout
            return 0

        def kill(self) -> None:
            raise AssertionError("kill should not be called for a healthy process")

    def fake_start_server_subprocess(
        config_path: Path,
        *,
        env: dict[str, str] | None = None,
        cwd: Path | None = None,
        stdout=None,
        device_config: Path | None = None,
    ):
        recorded["popen"] = (
            (config_path,),
            {
                "env": env,
                "cwd": cwd,
                "stdout": stdout,
                "device_config": device_config,
            },
        )
        return FakeProcess()

    def fake_build_release_smoke_config(
        source_config: Path,
        runtime_root: Path,
        *,
        host: str,
        port: int,
    ) -> Path:
        config_path = tmp_path / "release-smoke.yaml"
        config_path.write_text("server:\n  host: 127.0.0.1\n  port: 18081\n", encoding="utf-8")
        recorded["config"] = (source_config, runtime_root, host, port)
        return config_path

    monkeypatch.setattr(
        release_validation,
        "build_release_smoke_config",
        fake_build_release_smoke_config,
    )
    monkeypatch.setattr(
        release_validation,
        "validate_packaged_static_assets",
        lambda: tmp_path / "index.html",
    )
    import vibesensor.updates.isolated_server_runtime as _isolated_server_runtime

    monkeypatch.setattr(
        _isolated_server_runtime,
        "start_server_subprocess",
        fake_start_server_subprocess,
    )
    monkeypatch.setattr(
        _isolated_server_runtime,
        "terminate_subprocess",
        lambda process: (process.terminate(), process.wait(timeout=10.0)),
    )


def test_run_server_smoke_probes_health_and_static(monkeypatch, tmp_path: Path) -> None:
    recorded: dict[str, object] = {}
    _patch_release_smoke_process(monkeypatch, tmp_path, recorded)
    responses = [
        (
            200,
            "application/json",
            '{"status":"ok","startup_state":"ready","background_task_failures":{}}',
        ),
        (200, "text/html; charset=utf-8", "<html><title>VibeSensor</title></html>"),
    ]
    monkeypatch.setattr(release_validation, "_read_http", lambda url: responses.pop(0))

    run_server_smoke(
        SERVER_ROOT / "config.dev.yaml",
        host="127.0.0.1",
        port=18081,
        startup_timeout_s=5.0,
        extra_env={"VIBESENSOR_SERVE_STATIC": "0"},
    )

    popen_args, popen_kwargs = recorded["popen"]
    assert str(popen_args[0]).endswith("release-smoke.yaml")
    assert "VIBESENSOR_DISABLE_AUTO_APP" not in popen_kwargs["env"]
    assert popen_kwargs["env"]["VIBESENSOR_SERVE_STATIC"] == "0"
    assert popen_kwargs["env"]["VIBESENSOR_UPDATE_STATE_PATH"].endswith("update_status.json")
    assert popen_kwargs["device_config"] == SERVER_ROOT / "config.dev.yaml"
    assert recorded["config"][2:] == ("127.0.0.1", 18081)
    assert recorded["terminated"] is True


def test_run_server_smoke_retries_until_server_is_ready(monkeypatch, tmp_path: Path) -> None:
    """Uses the boot check's rule: a sensor warning does not fail the release."""
    recorded: dict[str, object] = {}
    _patch_release_smoke_process(monkeypatch, tmp_path, recorded)
    responses = [
        (
            200,
            "application/json",
            '{"status":"ok","startup_state":"booting","background_task_failures":{}}',
        ),
        (
            200,
            "application/json",
            '{"status":"warn","startup_state":"ready","background_task_failures":{},'
            '"degradation_reasons":["frames_dropped"]}',
        ),
        (200, "text/html; charset=utf-8", "<html><title>VibeSensor</title></html>"),
    ]
    monkeypatch.setattr(release_validation, "_read_http", lambda url: responses.pop(0))

    run_server_smoke(
        SERVER_ROOT / "config.dev.yaml",
        host="127.0.0.1",
        port=18081,
        startup_timeout_s=1.0,
    )

    assert responses == []
    assert recorded["terminated"] is True


def test_run_server_smoke_does_not_retry_non_retryable_startup_failure(
    monkeypatch,
    tmp_path: Path,
) -> None:
    recorded: dict[str, object] = {}
    _patch_release_smoke_process(monkeypatch, tmp_path, recorded)
    responses = [
        (
            200,
            "application/json",
            '{"status":"ok","startup_state":"ready","background_task_failures":{"boot":"boom"}}',
        ),
        (
            200,
            "application/json",
            '{"status":"ok","startup_state":"ready","background_task_failures":{}}',
        ),
        (200, "text/html; charset=utf-8", "<html><title>VibeSensor</title></html>"),
    ]
    monkeypatch.setattr(release_validation, "_read_http", lambda url: responses.pop(0))

    with pytest.raises(RuntimeError, match="Managed startup task failed"):
        run_server_smoke(
            SERVER_ROOT / "config.dev.yaml",
            host="127.0.0.1",
            port=18081,
            startup_timeout_s=1.0,
        )

    assert len(responses) == 2
    assert recorded["terminated"] is True


def test_run_server_smoke_times_out_with_last_error(monkeypatch, tmp_path: Path) -> None:
    recorded: dict[str, object] = {}
    _patch_release_smoke_process(monkeypatch, tmp_path, recorded)
    monkeypatch.setattr(
        release_validation,
        "_read_http",
        lambda url: (503, "text/plain", "still starting"),
    )

    with pytest.raises(
        RuntimeError,
        match="Release smoke validation timed out waiting for server readiness",
    ):
        run_server_smoke(
            SERVER_ROOT / "config.dev.yaml",
            host="127.0.0.1",
            port=18081,
            startup_timeout_s=0.0,
        )

    assert recorded["terminated"] is True


def test_validate_packaged_static_assets_requires_index(monkeypatch) -> None:
    original_is_file = Path.is_file
    static_dir = Path("/tmp/fake-vibesensor") / "static"

    def fake_import_module(name: str):
        class _Module:
            __file__ = str(static_dir / "app.py")

        return _Module()

    monkeypatch.setattr(importlib, "import_module", fake_import_module)
    monkeypatch.setattr(
        Path,
        "is_file",
        lambda self: False if self == static_dir / "index.html" else original_is_file(self),
    )

    with pytest.raises(RuntimeError, match="Missing packaged UI asset"):
        validate_packaged_static_assets()


def test_validate_packaged_static_assets_requires_the_ui_build_record(
    monkeypatch, tmp_path: Path
) -> None:
    """Without it a release install reports no commit or asset hashes in update status."""
    static_dir = tmp_path / "vibesensor" / "static"
    static_dir.mkdir(parents=True)
    (static_dir / "index.html").write_text("<html></html>", encoding="utf-8")

    class _Module:
        __file__ = str(tmp_path / "vibesensor" / "app" / "__init__.py")

    monkeypatch.setattr(importlib, "import_module", lambda _name: _Module())

    with pytest.raises(RuntimeError, match=r"\.vibesensor-ui-build\.json"):
        validate_packaged_static_assets()
    (static_dir / ".vibesensor-ui-build.json").write_text("{}", encoding="utf-8")
    assert validate_packaged_static_assets() == static_dir / "index.html"


def test_a_server_that_never_gets_ready_fails_the_smoke_test_at_its_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reading the output of a server still running blocked until it exited on its own."""
    from vibesensor.updates import isolated_server_runtime

    def start_unready_server(_config: Path, **kwargs: object) -> subprocess.Popen[str]:
        script = "print('starting', flush=True); import time; time.sleep(20)"
        return subprocess.Popen(
            [sys.executable, "-c", script],
            stdout=kwargs["stdout"],  # type: ignore[arg-type]
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
        )

    monkeypatch.setattr(isolated_server_runtime, "start_server_subprocess", start_unready_server)
    started = time.monotonic()

    with pytest.raises(RuntimeError, match=r"timed out(.|\n)*Output:\nstarting"):
        run_server_smoke(
            SERVER_ROOT / "config.dev.yaml",
            host="127.0.0.1",
            port=9,  # discard: nothing serves health here
            startup_timeout_s=1.0,
            require_packaged_static=False,
        )

    assert time.monotonic() - started < 10


def _set(path: tuple[str | int, ...], value: object):
    def mutate(manifest: dict[str, object]) -> None:
        target: object = manifest
        for key in path[:-1]:
            target = target[key]  # type: ignore[index]
        target[path[-1]] = value  # type: ignore[index]

    return mutate


_SEGMENT = ("environments", 0, "segments", 0)


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(_set(("generated_from",), 7), id="generated_from-number"),
        pytest.param(_set(("generated_from",), None), id="generated_from-null"),
        pytest.param(_set(("environments",), None), id="environments-null"),
        pytest.param(_set(("environments", 0, "chip"), None), id="chip-null"),
        pytest.param(_set(("environments", 0, "chip"), ""), id="chip-empty"),
        pytest.param(_set(("environments", 0, "name"), 1), id="name-number"),
        pytest.param(_set(("environments", 0, "segments"), {}), id="segments-object"),
        pytest.param(_set((*_SEGMENT, "offset"), 65536), id="offset-number"),
        pytest.param(_set((*_SEGMENT, "offset"), "0xZZ"), id="offset-not-hex"),
        pytest.param(_set((*_SEGMENT, "file"), "../firmware.bin"), id="file-outside"),
        pytest.param(_set((*_SEGMENT, "sha256"), "0" * 64), id="sha-mismatch"),
        pytest.param(_set((*_SEGMENT, "sha256"), None), id="sha-null"),
    ],
)
def test_the_release_gate_refuses_every_manifest_the_pi_would_refuse(
    tmp_path: Path, mutate
) -> None:
    """A release must never ship a firmware bundle the Pi then cannot flash."""
    from vibesensor.updates.firmware.firmware_bundle import validate_bundle

    manifest = _firmware_manifest(segments=[_firmware_segment()])
    mutate(manifest)
    dist_dir = _write_firmware_dist(tmp_path, manifest=manifest)
    (dist_dir.parent / "firmware.bin").write_bytes(b"firmware")

    with pytest.raises(ValueError):
        validate_bundle(dist_dir)
    assert validate_firmware_dist(dist_dir) != []


def test_the_smoke_probe_reads_real_http_answers_and_reports_an_unreachable_server() -> None:
    """A 503 while the server starts must come back as a status the probe retries."""
    import socket
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/index.html":
                status, kind, body = 200, "text/html; charset=iso-8859-1", "Café VibeSensor"
                data = body.encode("iso-8859-1")
            else:
                status, kind = 503, "application/json"
                data = b'{"detail": "starting"}'
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_args: object) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        assert release_validation._read_http(f"{base}/index.html") == (
            200,
            "text/html; charset=iso-8859-1",
            "Café VibeSensor",
        )
        assert release_validation._read_http(f"{base}/api/health") == (
            503,
            "application/json",
            '{"detail": "starting"}',
        )
    finally:
        server.shutdown()
        server.server_close()

    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        closed_port = free.getsockname()[1]
    with pytest.raises(OSError, match="release smoke network request failed"):
        release_validation._read_http(f"http://127.0.0.1:{closed_port}/api/health")
