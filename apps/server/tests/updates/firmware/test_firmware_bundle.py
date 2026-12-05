from __future__ import annotations

import json
from pathlib import Path

import msgspec
import pytest
from test_support.firmware_bundles import write_firmware_bundle

from vibesensor.updates.firmware.firmware_bundle import (
    flash_manifest_record_from_json,
    parse_manifest,
    read_meta,
    validate_bundle,
    write_meta,
)
from vibesensor.updates.firmware.firmware_types import (
    BundleMeta,
    FlashManifestRecord,
    ManifestEnvironmentRecord,
    ManifestSegmentRecord,
)


def test_flash_manifest_record_round_trips_and_parses_domain() -> None:
    record = FlashManifestRecord(
        generated_from="deadbeef",
        environments=[
            ManifestEnvironmentRecord(
                name="esp32dev",
                segments=[
                    ManifestSegmentRecord(
                        file="esp32dev/firmware.bin",
                        offset="0x10000",
                        sha256="a" * 64,
                    )
                ],
            )
        ],
    )

    decoded = flash_manifest_record_from_json(msgspec.json.encode(record))
    manifest = parse_manifest(decoded)

    assert decoded == record
    assert manifest.generated_from == "deadbeef"
    assert manifest.environments[0].name == "esp32dev"
    assert manifest.environments[0].segments[0].file == "esp32dev/firmware.bin"


def test_write_meta_round_trips_with_read_meta(tmp_path: Path) -> None:
    bundle_dir = tmp_path / "bundle"
    bundle_dir.mkdir()
    meta = BundleMeta(
        tag="fw-main-abc1234",
        asset="vibesensor-fw-main-abc1234.zip",
        timestamp="2026-01-01T00:00:00+00:00",
        sha256="a" * 64,
        source="downloaded",
    )

    write_meta(bundle_dir, meta)

    assert read_meta(bundle_dir) == meta


def test_read_meta_rejects_corrupt_json(tmp_path: Path) -> None:
    bundle_dir = tmp_path / "bundle"
    bundle_dir.mkdir()
    (bundle_dir / "_meta.json").write_text("{not-json", encoding="utf-8")

    with pytest.raises(ValueError, match="metadata is corrupt"):
        read_meta(bundle_dir)


def test_validate_bundle_rejects_corrupt_manifest_json(tmp_path: Path) -> None:
    bundle_dir = tmp_path / "bundle"
    bundle_dir.mkdir()
    (bundle_dir / "flash.json").write_text("{not-json", encoding="utf-8")

    with pytest.raises(ValueError, match="Firmware manifest is corrupt"):
        validate_bundle(bundle_dir)


def test_validate_bundle_succeeds(tmp_path: Path) -> None:
    bundle_dir = tmp_path / "bundle"
    write_firmware_bundle(bundle_dir)

    manifest = validate_bundle(bundle_dir)

    assert len(manifest.environments) == 1
    assert manifest.environments[0].name == "m5stack_atom"
    assert manifest.environments[0].chip == "esp32"
    assert [(segment.file, segment.offset) for segment in manifest.environments[0].segments] == [
        ("m5stack_atom/bootloader.bin", "0x1000"),
        ("m5stack_atom/partitions.bin", "0x8000"),
        ("m5stack_atom/firmware.bin", "0x10000"),
    ]


def test_validate_bundle_rejects_an_environment_without_a_chip(tmp_path: Path) -> None:
    # Bundles from before the manifest named each env's chip cannot be flashed safely.
    bundle_dir = tmp_path / "bundle"
    write_firmware_bundle(bundle_dir)
    manifest_path = bundle_dir / "flash.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    del manifest["environments"][0]["chip"]
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(ValueError, match="does not name its chip"):
        validate_bundle(bundle_dir)


def test_validate_bundle_fails_missing_manifest(tmp_path: Path) -> None:
    bundle_dir = tmp_path / "empty"
    bundle_dir.mkdir()

    with pytest.raises(ValueError, match="missing manifest"):
        validate_bundle(bundle_dir)


def test_validate_bundle_fails_missing_binary(tmp_path: Path) -> None:
    bundle_dir = tmp_path / "bundle"
    write_firmware_bundle(bundle_dir)
    (bundle_dir / "m5stack_atom" / "firmware.bin").unlink()

    with pytest.raises(ValueError, match="missing referenced binary"):
        validate_bundle(bundle_dir)


def test_validate_bundle_fails_checksum_mismatch(tmp_path: Path) -> None:
    bundle_dir = tmp_path / "bundle"
    write_firmware_bundle(bundle_dir)
    (bundle_dir / "m5stack_atom" / "firmware.bin").write_bytes(b"corrupted")

    with pytest.raises(ValueError, match="Checksum mismatch"):
        validate_bundle(bundle_dir)


def _corrupt_first_segment(bundle_dir: Path, **changes: object) -> None:
    manifest_path = bundle_dir / "flash.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    segment = manifest["environments"][0]["segments"][0]
    for key, value in changes.items():
        if value is None:
            del segment[key]
        else:
            segment[key] = value
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        pytest.param({"offset": None}, "no flash offset", id="offset-missing"),
        pytest.param({"offset": 4096}, "corrupt", id="offset-not-a-string"),
        pytest.param({"offset": "bootloader"}, "not a flash offset", id="offset-not-a-number"),
        pytest.param({"file": None}, "no file", id="file-missing"),
        pytest.param({"file": "../outside.bin"}, "outside the bundle", id="file-outside"),
        pytest.param({"file": "/etc/hostname"}, "outside the bundle", id="file-absolute"),
    ],
)
def test_a_bundle_with_a_broken_segment_is_never_flashed_without_it(
    tmp_path: Path, changes: dict[str, object], message: str
) -> None:
    """A segment the manifest names but cannot place was skipped, so the flash
    went ahead without that image (a bootloader or partition table)."""
    bundle_dir = tmp_path / "bundle"
    write_firmware_bundle(bundle_dir)
    (tmp_path / "outside.bin").write_bytes(b"not part of the bundle")
    _corrupt_first_segment(bundle_dir, **changes)

    with pytest.raises(ValueError, match=message):
        validate_bundle(bundle_dir)
