"""Filesystem bundle helpers for firmware cache management."""

from __future__ import annotations

import hashlib
import os
import tempfile
import zipfile
import zlib
from pathlib import Path

import msgspec

from vibesensor.updates.artifact_validation import sha256_file

__all__ = [
    "MANIFEST_FILE",
    "BundleMeta",
    "FlashManifest",
    "ManifestEnvironment",
    "ManifestSegment",
    "dir_sha256",
    "extract_bundle_archive",
    "read_manifest",
    "read_meta",
    "safe_extractall",
    "select_environment",
    "validate_bundle",
    "write_meta",
]

_META_FILE = "_meta.json"
MANIFEST_FILE = "flash.json"


class ManifestSegment(msgspec.Struct, kw_only=True, frozen=True):
    """One image of a build: where it is in the bundle and where it goes in flash."""

    file: str = ""
    offset: str = ""
    sha256: str = ""


class ManifestEnvironment(msgspec.Struct, kw_only=True, frozen=True):
    """A PlatformIO build env: its chip, the version its image reports, and its segments.

    ``firmware_version`` is empty for bundles built before firmware version stamping.
    """

    name: str = ""
    chip: str = ""
    firmware_version: str = ""
    segments: list[ManifestSegment] = []


class FlashManifest(msgspec.Struct, kw_only=True, frozen=True):
    """A bundle's ``flash.json``; a field of the wrong type is an error, never blanked."""

    generated_from: str = ""
    environments: list[ManifestEnvironment] = []


class BundleMeta(msgspec.Struct, kw_only=True, frozen=True):
    """Where a bundle came from; its ``_meta.json``."""

    tag: str = ""
    asset: str = ""
    timestamp: str = ""
    sha256: str = ""
    source: str = ""  # "downloaded" or "baseline"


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
        return msgspec.json.decode(manifest_path.read_bytes(), type=FlashManifest)
    except (msgspec.DecodeError, OSError) as exc:
        raise ValueError(f"Firmware manifest is corrupt in {bundle_dir}: {exc}") from exc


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
                actual = sha256_file(seg_path)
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
        return msgspec.json.decode(meta_path.read_bytes(), type=BundleMeta)
    except (msgspec.DecodeError, OSError) as exc:
        raise ValueError(f"Firmware bundle metadata is corrupt in {bundle_dir}: {exc}") from exc


def write_meta(bundle_dir: Path, meta: BundleMeta) -> None:
    """Atomically write metadata to the bundle directory.

    Uses a temp-file + ``os.replace`` so a crash mid-write never leaves
    a truncated ``_meta.json``.
    """
    with tempfile.NamedTemporaryFile(
        dir=bundle_dir, prefix="._meta_", suffix=".tmp", delete_on_close=False
    ) as tmp:
        tmp.write(msgspec.json.encode(meta) + b"\n")
        tmp.flush()
        os.fsync(tmp.fileno())
        tmp.close()
        Path(tmp.name).replace(bundle_dir / _META_FILE)


def dir_sha256(directory: Path) -> str:
    """Compute a SHA256 hash over all files in a directory (sorted, deterministic)."""
    digest = hashlib.sha256()
    for path in sorted(directory.rglob("*")):
        if path.is_file():
            digest.update(str(path.relative_to(directory)).encode())
            digest.update(b"\0")  # separator between path and content
            with path.open("rb") as file:
                while chunk := file.read(65536):
                    digest.update(chunk)
    return digest.hexdigest()
