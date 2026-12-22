"""Runtime/build metadata collection for update status reporting."""

from __future__ import annotations

import hashlib
import json
import logging
import subprocess
from pathlib import Path

from vibesensor.updates.models import UpdateRuntimeDetails

LOGGER = logging.getLogger(__name__)

UI_BUILD_METADATA_FILE = ".vibesensor-ui-build.json"
_PACKAGED_STATIC_DIR = Path(__file__).resolve().parents[2] / "static"


def hash_tree(root: Path, *, ignore_names: set[str]) -> str:
    """Deterministic SHA-256 of a directory tree (sorted, filtered)."""
    if not root.exists():
        return ""
    hasher = hashlib.sha256()
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        relative = path.relative_to(root)
        if any(part in ignore_names for part in relative.parts):
            continue
        hasher.update(str(relative.as_posix()).encode("utf-8"))
        hasher.update(b"\0")
        try:
            hasher.update(path.read_bytes())
        except OSError:
            continue
        hasher.update(b"\0")
    return hasher.hexdigest()


def _git_head(repo: Path) -> str:
    if not (repo / ".git").exists():
        return ""
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except OSError:
        LOGGER.debug("git rev-parse failed; commit hash unavailable", exc_info=True)
        return ""
    return proc.stdout.strip() if proc.returncode == 0 else ""


def _read_ui_build_record(static_root: Path) -> dict[str, object]:
    """The build record beside the static assets; empty when missing or unreadable."""
    try:
        record = json.loads((static_root / UI_BUILD_METADATA_FILE).read_bytes())
    except (OSError, ValueError):
        return {}
    return record if isinstance(record, dict) else {}


def collect_runtime_details(
    repo: Path, *, packaged_static: Path = _PACKAGED_STATIC_DIR
) -> UpdateRuntimeDetails:
    """Collect runtime versioning and static-asset verification details.

    A source checkout verifies its own static build against its UI sources. A
    release install has neither ``.git`` nor UI sources: its commit is stamped
    into ``vibesensor._version`` and its static assets, with their build
    record, ship inside the wheel.
    """
    ui_root = repo / "apps" / "ui"
    repo_static = repo / "apps" / "server" / "vibesensor" / "static"
    static_root = repo_static if repo_static.exists() else packaged_static

    from vibesensor import __version__
    from vibesensor._version import __commit__

    record = _read_ui_build_record(static_root)
    static_build_source_hash = str(record.get("ui_source_hash") or "")
    static_build_assets_hash = str(record.get("static_assets_hash") or "")
    static_build_commit = str(record.get("git_commit") or "")
    static_assets_hash = hash_tree(static_root, ignore_names={UI_BUILD_METADATA_FILE})
    # Without UI sources the build record is the best statement of what the assets came from.
    ui_source_hash = (
        hash_tree(ui_root, ignore_names={"node_modules", "dist", ".git", ".npm-ci-lock.sha256"})
        if ui_root.exists()
        else static_build_source_hash
    )
    assets_verified = (
        bool(ui_source_hash)
        and bool(static_assets_hash)
        and ui_source_hash == static_build_source_hash
        and static_assets_hash == static_build_assets_hash
    )
    return UpdateRuntimeDetails(
        version=__version__,
        commit=_git_head(repo) or __commit__,
        ui_source_hash=ui_source_hash,
        static_assets_hash=static_assets_hash,
        static_build_source_hash=static_build_source_hash,
        static_build_commit=static_build_commit,
        assets_verified=assets_verified,
        has_packaged_static=(packaged_static / "index.html").exists(),
    )
