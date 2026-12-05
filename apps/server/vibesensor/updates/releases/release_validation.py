"""Release and artifact validation helpers used by CI and release workflows."""

from __future__ import annotations

import argparse
import json
import signal
import sys
import tempfile
import time
from collections.abc import Sequence
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from vibesensor.domain.sensor_firmware import is_firmware_identity
from vibesensor.updates.artifact_validation import sha256_file, wheel_metadata_validation_errors
from vibesensor.updates.boot_check import not_working_reason
from vibesensor.updates.firmware.esp_flash_types import SENSOR_FIRMWARE_ENV

_RELEASE_SMOKE_RETRY_WAIT_S = 0.5


class _RetryableReleaseSmokeReadinessError(RuntimeError):
    __slots__ = ("detail",)

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


def build_release_smoke_config(
    source_config: Path,
    runtime_root: Path,
    *,
    host: str,
    port: int,
) -> Path:
    from vibesensor.updates.isolated_server_runtime import build_isolated_server_config

    udp_data_port = port + 1000
    udp_control_port = port + 1001
    return build_isolated_server_config(
        source_config,
        runtime_root,
        host=host,
        port=port,
        udp_data_port=udp_data_port,
        udp_control_port=udp_control_port,
        config_name="release-smoke.yaml",
    ).config_path


def validate_firmware_dist(dist_dir: Path) -> list[str]:
    errors: list[str] = []
    manifest_path = dist_dir / "flash.json"
    if not manifest_path.is_file():
        return [f"Missing firmware manifest: {manifest_path}"]

    try:
        manifest = json.loads(manifest_path.read_bytes())
    except json.JSONDecodeError as exc:
        return [f"Invalid firmware manifest JSON: {exc}"]
    except OSError as exc:
        return [str(exc)]

    if not isinstance(manifest, dict):
        return ["Firmware manifest root must be a JSON object"]
    # The Pi decodes every listed field by type and refuses the whole bundle on one mismatch.
    if not isinstance(manifest.get("generated_from", ""), str):
        errors.append("Firmware manifest generated_from must be a string")

    environments = manifest.get("environments", [])
    if not isinstance(environments, list):
        return ["Firmware manifest environments must be a JSON array"]
    if not environments:
        return ["Firmware manifest must contain at least one environment"]

    seen_names: set[str] = set()
    for index, environment in enumerate(environments):
        prefix = f"environments[{index}]"
        if not isinstance(environment, dict):
            errors.append(f"{prefix} must be a JSON object")
            continue

        env_name = environment.get("name", "")
        if not isinstance(env_name, str) or not env_name:
            errors.append(f"{prefix}.name must be a non-empty string")
            continue
        if env_name in seen_names:
            errors.append(f"Duplicate firmware environment name: {env_name}")
        seen_names.add(env_name)

        chip = environment.get("chip", "")
        if not isinstance(chip, str) or not chip:
            errors.append(f"{prefix}.chip must name the esptool chip")

        firmware_version = environment.get("firmware_version", "")
        if not isinstance(firmware_version, str) or not is_firmware_identity(firmware_version):
            errors.append(
                f"{prefix}.firmware_version must be the build identity the image reports "
                "(fw-<date>+<digest>)"
            )

        segments = environment.get("segments", [])
        if not isinstance(segments, list) or not segments:
            errors.append(f"{prefix}.segments must contain at least one segment")
            continue

        firmware_seen = False
        for seg_index, segment in enumerate(segments):
            seg_prefix = f"{prefix}.segments[{seg_index}]"
            if not isinstance(segment, dict):
                errors.append(f"{seg_prefix} must be a JSON object")
                continue

            file_name = segment.get("file", "")
            offset = segment.get("offset", "")
            sha256 = segment.get("sha256", "")
            if not isinstance(file_name, str) or not file_name:
                errors.append(f"{seg_prefix}.file must be a non-empty string")
                continue
            if not isinstance(offset, str) or not _is_hex_offset(offset):
                errors.append(f"{seg_prefix}.offset must be a hex string")
            if not isinstance(sha256, str) or len(sha256) != 64:
                errors.append(f"{seg_prefix}.sha256 must be a 64-character hex digest")

            artifact_path = dist_dir / file_name
            # The Pi refuses a bundle whose segment points outside it.
            if not artifact_path.resolve().is_relative_to(dist_dir.resolve()):
                errors.append(f"{seg_prefix}.file must be inside the dist directory")
                continue
            if not artifact_path.is_file():
                errors.append(f"{seg_prefix} missing artifact file: {artifact_path}")
                continue

            if artifact_path.name == "firmware.bin":
                firmware_seen = True

            actual_sha = sha256_file(artifact_path)
            if sha256 != actual_sha:
                errors.append(
                    f"{seg_prefix} sha256 mismatch for {file_name}: "
                    f"expected {sha256}, got {actual_sha}",
                )

        if not firmware_seen:
            errors.append(f"{prefix} does not include firmware.bin")

    if SENSOR_FIRMWARE_ENV not in seen_names:
        errors.append(
            f"Firmware manifest has no '{SENSOR_FIRMWARE_ENV}' environment, "
            "which the Pi flasher writes to sensors"
        )
    return errors


def _is_hex_offset(offset: str) -> bool:
    if not offset.startswith("0x"):
        return False
    try:
        int(offset, 16)
    except ValueError:
        return False
    return True


def validate_release_wheel_metadata(
    wheel_path: Path,
    *,
    expected_version: str,
) -> list[str]:
    """Return metadata validation errors for a built server release wheel."""

    return wheel_metadata_validation_errors(
        wheel_path,
        expected_name="vibesensor",
        expected_version=expected_version,
    )


def _read_http(url: str) -> tuple[int, str, str]:
    """Fetch a URL and return status, content type, and decoded body text."""

    request = Request(url, headers={"Connection": "close"})
    try:
        with urlopen(request, timeout=3.0) as response:
            charset = response.headers.get_content_charset() or "utf-8"
            body = response.read().decode(charset, errors="replace")
            return response.status, response.headers.get("Content-Type", ""), body
    except HTTPError as exc:
        charset = exc.headers.get_content_charset() if exc.headers is not None else None
        body = exc.read().decode(charset or "utf-8", errors="replace")
        content_type = exc.headers.get("Content-Type", "") if exc.headers is not None else ""
        return exc.code, content_type, body
    except URLError as exc:
        reason = exc.reason if exc.reason is not None else exc
        raise OSError(f"release smoke network request failed for {url}: {reason}") from exc


def packaged_static_index_path() -> Path:
    """Resolve the packaged UI index.html path from the installed app module."""

    import importlib

    app_module = importlib.import_module("vibesensor.app")
    module_file = app_module.__file__
    if module_file is None:
        raise RuntimeError("vibesensor.app module is missing __file__")
    return Path(module_file).resolve().parent.parent / "static" / "index.html"


def validate_packaged_static_assets() -> Path:
    """Require the packaged UI and its build record (commit and hashes for update status)."""
    # Imported here: the manifest and metadata subcommands run without the app's deps.
    from vibesensor.updates.status.runtime_details import UI_BUILD_METADATA_FILE

    index_path = packaged_static_index_path()
    for path in (index_path, index_path.with_name(UI_BUILD_METADATA_FILE)):
        if not path.is_file():
            raise RuntimeError(f"Missing packaged UI asset: {path}")
    return index_path


def run_server_smoke(
    source_config: Path,
    *,
    host: str,
    port: int,
    startup_timeout_s: float = 45.0,
    require_packaged_static: bool = True,
    extra_env: dict[str, str] | None = None,
) -> None:
    from vibesensor.updates.isolated_server_runtime import (
        build_isolated_server_env,
        start_server_subprocess,
        terminate_subprocess,
    )

    if require_packaged_static:
        validate_packaged_static_assets()

    with tempfile.TemporaryDirectory(prefix="vibesensor-release-smoke-") as tmp_dir_text:
        tmp_dir = Path(tmp_dir_text)
        config_path = build_release_smoke_config(source_config, tmp_dir, host=host, port=port)
        env = build_isolated_server_env(
            tmp_dir,
            extra_env=extra_env,
        )
        # A file, not a pipe: nothing reads the output while the server runs (a
        # full pipe would stall it), and reading a pipe on a timeout blocks
        # until the still-running server exits.
        log_path = tmp_dir / "server.log"
        log_file = log_path.open("w", encoding="utf-8")
        process = start_server_subprocess(
            config_path,
            env=env,
            stdout=log_file,
            device_config=source_config,
        )

        def _output() -> str:
            log_file.flush()
            return log_path.read_text(encoding="utf-8", errors="replace")

        try:
            health_url = f"http://{host}:{port}/api/health"
            index_url = f"http://{host}:{port}/index.html"

            def _probe_readiness() -> None:
                if process.poll() is not None:
                    raise RuntimeError(
                        "Release smoke server exited before becoming healthy.\n"
                        f"Output:\n{_output()}",
                    )
                status, content_type, body = _read_http(health_url)
                if status != 200:
                    raise _RetryableReleaseSmokeReadinessError(
                        f"Health endpoint returned HTTP {status}",
                    )
                payload = json.loads(body)
                if not isinstance(payload, dict):
                    raise RuntimeError(f"Unexpected health payload: {payload}")
                if payload.get("background_task_failures"):
                    raise RuntimeError(f"Managed startup task failed: {payload}")
                # The boot check's rule, so a release that passes here is not
                # reverted on the device for the same payload.
                reason = not_working_reason(payload)
                if reason is not None:
                    raise _RetryableReleaseSmokeReadinessError(
                        f"Server not working yet ({reason}): {payload}",
                    )
                index_status, index_type, index_body = _read_http(index_url)
                if index_status != 200:
                    raise _RetryableReleaseSmokeReadinessError(
                        f"Static index returned HTTP {index_status}",
                    )
                if "text/html" not in index_type:
                    raise RuntimeError(
                        f"Static index content type mismatch: {index_type}",
                    )
                if "VibeSensor" not in index_body:
                    raise RuntimeError(
                        "Static index content did not include application title",
                    )

            started = time.monotonic()
            while True:
                try:
                    _probe_readiness()
                    return
                except (OSError, _RetryableReleaseSmokeReadinessError) as exc:
                    if time.monotonic() - started >= startup_timeout_s:
                        raise RuntimeError(
                            "Release smoke validation timed out waiting for server readiness.\n"
                            f"Last error: {exc}\n"
                            f"Output:\n{_output()}",
                        ) from exc
                time.sleep(_RELEASE_SMOKE_RETRY_WAIT_S)
        finally:
            terminate_subprocess(process)
            log_file.close()


def _cmd_validate_firmware_manifest(args: argparse.Namespace) -> int:
    errors = validate_firmware_dist(args.dist_dir)
    if errors:
        for error in errors:
            print(error, file=sys.stderr)
        return 1
    print(f"Validated firmware manifest: {args.dist_dir / 'flash.json'}")
    return 0


def _exit_on_sigterm(signum: int, _frame: object) -> None:
    raise SystemExit(128 + signum)


def _cmd_smoke_server(args: argparse.Namespace) -> int:
    # The updater stops a cancelled or timed-out smoke test with SIGTERM; as
    # an exit, it runs the cleanup that stops the server (in its own session).
    signal.signal(signal.SIGTERM, _exit_on_sigterm)
    run_server_smoke(args.config, host=args.host, port=args.port, startup_timeout_s=args.timeout)
    print(f"Validated release server boot path on http://{args.host}:{args.port}")
    return 0


def _cmd_validate_wheel_metadata(args: argparse.Namespace) -> int:
    errors = validate_release_wheel_metadata(
        args.wheel_path,
        expected_version=args.expected_version,
    )
    if errors:
        for error in errors:
            print(error, file=sys.stderr)
        return 1
    print(f"Validated release wheel metadata: {args.wheel_path}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Validate VibeSensor release artifacts")
    subparsers = parser.add_subparsers(dest="command", required=True)

    smoke_parser = subparsers.add_parser(
        "smoke-server",
        help="Boot the packaged server and probe health/static endpoints",
    )
    smoke_parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Base YAML config to adapt for smoke validation",
    )
    smoke_parser.add_argument("--host", default="127.0.0.1")
    smoke_parser.add_argument("--port", type=int, default=18080)
    smoke_parser.add_argument("--timeout", type=float, default=45.0)
    smoke_parser.set_defaults(handler=_cmd_smoke_server)

    firmware_parser = subparsers.add_parser(
        "validate-firmware-manifest",
        help="Validate firmware dist/flash.json and referenced artifacts",
    )
    firmware_parser.add_argument("--dist-dir", type=Path, required=True)
    firmware_parser.set_defaults(handler=_cmd_validate_firmware_manifest)

    wheel_parser = subparsers.add_parser(
        "validate-wheel-metadata",
        help="Validate built server wheel metadata for release publishing",
    )
    wheel_parser.add_argument("--wheel-path", type=Path, required=True)
    wheel_parser.add_argument("--expected-version", required=True)
    wheel_parser.set_defaults(handler=_cmd_validate_wheel_metadata)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.handler(args))


if __name__ == "__main__":
    raise SystemExit(main())
