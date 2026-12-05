"""Filesystem bundle helpers for firmware cache management."""

from __future__ import annotations

import hashlib
import os
import tempfile
import zipfile
import zlib
from collections.abc import Mapping
from pathlib import Path

import msgspec

from vibesensor.common.json_types import is_json_object
from vibesensor.updates.firmware.firmware_types import (
    BundleMeta,
    FlashManifest,
    FlashManifestRecord,
    ManifestEnvironment,
    ManifestSegment,
)

__all__ = [
    "MANIFEST_FILE",
    "bundle_meta_from_json",
    "bundle_meta_to_json",
    "dir_sha256",
    "extract_bundle_archive",
    "flash_manifest_record_from_json",
    "parse_manifest",
    "read_manifest",
    "read_meta",
    "safe_extractall",
    "select_environment",
    "validate_bundle",
    "write_meta",
]

_META_FILE = "_meta.json"
MANIFEST_FILE = "flash.json"


def flash_manifest_record_from_json(raw: bytes | str) -> FlashManifestRecord:
    """Decode ``flash.json``; a field of the wrong type is an error, never blanked."""
    return msgspec.json.decode(raw, type=FlashManifestRecord)


def bundle_meta_from_json(raw: bytes | str) -> BundleMeta:
    try:
        return msgspec.json.decode(raw, type=BundleMeta)
    except msgspec.ValidationError as exc:
        decoded = msgspec.json.decode(raw)
        if not is_json_object(decoded):
            raise ValueError("Firmware bundle metadata root must be a JSON object") from exc
        return _bundle_meta_from_object(decoded)


def bundle_meta_to_json(meta: BundleMeta) -> bytes:
    return msgspec.json.encode(meta) + b"\n"


def safe_extractall(zf: zipfile.ZipFile, dest: Path) -> None:
    """Extract *zf* into *dest*, rejecting entries that escape the target directory."""
    dest_resolved = dest.resolve()
    for member in zf.infolist():
        target = (dest / member.filename).resolve()
        if not target.is_relative_to(dest_resolved):
            raise ValueError(
                f"Zip entry '{member.filename}' would extract outside the target directory",
            )
    zf.extractall(dest)


def extract_bundle_archive(zip_path: Path, dest_dir: Path) -> Path:
    """Extract a downloaded firmware bundle archive into *dest_dir*."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(zip_path) as zf:
            safe_extractall(zf, dest_dir)
    except (zipfile.BadZipFile, zlib.error, EOFError) as exc:
        # A cut-off or damaged download: a ValueError like every other bad bundle, which
        # the refresh reports instead of a traceback.
        raise ValueError(f"Firmware bundle archive {zip_path.name} is corrupt: {exc}") from exc
    zip_path.unlink()
    return dest_dir


def parse_manifest(record: FlashManifestRecord) -> FlashManifest:
    """The domain manifest of a decoded ``flash.json``, every segment kept as listed."""
    envs: list[ManifestEnvironment] = []
    for env_record in record.environments:
        if not env_record.name:
            continue
        envs.append(
            ManifestEnvironment(
                name=env_record.name,
                chip=env_record.chip,
                firmware_version=env_record.firmware_version,
                segments=[
                    ManifestSegment(
                        file=segment.file,
                        offset=segment.offset,
                        sha256=segment.sha256,
                    )
                    for segment in env_record.segments
                ],
            )
        )
    return FlashManifest(
        generated_from=record.generated_from,
        environments=envs,
    )


def read_manifest(bundle_dir: Path) -> FlashManifest:
    """Parse a bundle's manifest without checking its binaries.

    Raises ValueError with an actionable message if it is missing or corrupt.
    """
    manifest_path = bundle_dir / MANIFEST_FILE
    if not manifest_path.is_file():
        raise ValueError(
            f"Firmware bundle is missing manifest ({MANIFEST_FILE}) in {bundle_dir}. "
            "Run the updater while online or reinstall the Pi image.",
        )
    try:
        manifest_record = flash_manifest_record_from_json(manifest_path.read_bytes())
    except (msgspec.DecodeError, OSError, ValueError) as exc:
        raise ValueError(f"Firmware manifest is corrupt in {bundle_dir}: {exc}") from exc
    return parse_manifest(manifest_record)


def validate_bundle(bundle_dir: Path) -> FlashManifest:
    """Validate a firmware bundle directory.

    Raises ValueError with an actionable message if validation fails.
    Returns the parsed manifest on success.
    """
    manifest = read_manifest(bundle_dir)
    if not manifest.environments:
        raise ValueError(
            f"Firmware manifest in {bundle_dir} has no environments. The bundle may be incomplete.",
        )

    for env in manifest.environments:
        if not env.chip:
            raise ValueError(
                f"Firmware environment '{env.name}' in {bundle_dir} does not name its chip. "
                "Run the updater while online to fetch a current bundle.",
            )
        for seg in env.segments:
            seg_path = _segment_path(bundle_dir, env.name, seg)
            if not seg_path.is_file():
                raise ValueError(
                    f"Firmware bundle is missing referenced binary '{seg.file}' in {bundle_dir}. "
                    "The bundle is incomplete.",
                )
            if seg.sha256:
                actual = hashlib.sha256(seg_path.read_bytes()).hexdigest()
                if actual != seg.sha256:
                    raise ValueError(
                        f"Checksum mismatch for '{seg.file}': expected {seg.sha256}, "
                        f"got {actual}. The bundle may be corrupt.",
                    )
    return manifest


def _segment_path(bundle_dir: Path, env_name: str, seg: ManifestSegment) -> Path:
    """Where *seg*'s image is; a segment that cannot be placed fails the bundle.

    Skipping it would flash the sensor without that image (a bootloader or
    partition table), so a broken segment is an error.
    """
    where = f"Firmware environment '{env_name}' in {bundle_dir}"
    if not seg.file:
        raise ValueError(f"{where} lists a segment with no file. The bundle is corrupt.")
    if not seg.offset:
        raise ValueError(f"{where}: '{seg.file}' has no flash offset. The bundle is corrupt.")
    try:
        int(seg.offset, 0)
    except ValueError:
        raise ValueError(
            f"{where}: '{seg.offset}' of '{seg.file}' is not a flash offset. "
            "The bundle is corrupt.",
        ) from None
    seg_path = bundle_dir / seg.file
    if not seg_path.resolve().is_relative_to(bundle_dir.resolve()):
        raise ValueError(f"{where}: '{seg.file}' is outside the bundle. The bundle is corrupt.")
    return seg_path


def select_environment(manifest: FlashManifest, name: str) -> ManifestEnvironment:
    """Return the manifest environment built for *name*, never by list position."""
    for env in manifest.environments:
        if env.name == name:
            return env
    available = ", ".join(env.name for env in manifest.environments)
    raise ValueError(
        f"Firmware bundle has no '{name}' build (it has: {available}).",
    )


def read_meta(bundle_dir: Path) -> BundleMeta | None:
    """Read metadata from a bundle directory, or None if missing."""
    meta_path = bundle_dir / _META_FILE
    if not meta_path.is_file():
        return None
    try:
        return bundle_meta_from_json(meta_path.read_bytes())
    except (msgspec.DecodeError, OSError, ValueError) as exc:
        raise ValueError(f"Firmware bundle metadata is corrupt in {bundle_dir}: {exc}") from exc


def write_meta(bundle_dir: Path, meta: BundleMeta) -> None:
    """Atomically write metadata to the bundle directory.

    Uses a temp-file + ``os.replace`` so a crash mid-write never leaves
    a truncated ``_meta.json``.
    """
    meta_path = bundle_dir / _META_FILE
    payload = bundle_meta_to_json(meta)
    fd, tmp = tempfile.mkstemp(
        dir=str(bundle_dir),
        prefix="._meta_",
        suffix=".tmp",
    )
    try:
        os.write(fd, payload)
        os.fsync(fd)
    finally:
        os.close(fd)
    Path(tmp).replace(meta_path)


def _bundle_meta_from_object(payload: Mapping[str, object]) -> BundleMeta:
    return BundleMeta(
        tag=str(payload.get("tag", "")),
        asset=str(payload.get("asset", "")),
        timestamp=str(payload.get("timestamp", "")),
        sha256=str(payload.get("sha256", "")),
        source=str(payload.get("source", "")),
    )


def dir_sha256(directory: Path) -> str:
    """Compute a SHA256 hash over all files in a directory (sorted, deterministic)."""
    h = hashlib.sha256()
    _update = h.update  # local-bind for the tight read loop
    for fpath in sorted(directory.rglob("*")):
        if fpath.is_file():
            _update(str(fpath.relative_to(directory)).encode())
            _update(b"\0")  # separator between path and content
            with fpath.open("rb") as f:
                while True:
                    chunk = f.read(65536)
                    if not chunk:
                        break
                    _update(chunk)
    return h.hexdigest()
