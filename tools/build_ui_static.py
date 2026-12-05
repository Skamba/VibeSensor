#!/usr/bin/env python3
"""Build and sync the UI static assets into the server package.

This script is intentionally self-contained — it must run without the
``vibesensor`` package installed (e.g. in the Release-smoke CI job that
runs *before* ``pip install``).  Do not import from ``vibesensor`` here.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

# Keep in sync with vibesensor.updates.status.runtime_details.UI_BUILD_METADATA_FILE
UI_BUILD_METADATA_FILE = ".vibesensor-ui-build.json"


def _hash_tree(root: Path, *, ignore_names: set[str]) -> str:
    """Deterministic SHA-256 of a directory tree (sorted, filtered).

    Canonical copy lives in ``vibesensor.updates.status.runtime_details.hash_tree``; this
    local duplicate exists so the script stays self-contained.
    """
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
            with path.open("rb") as handle:
                while True:
                    chunk = handle.read(65536)
                    if not chunk:
                        break
                    hasher.update(chunk)
        except OSError:
            continue
        hasher.update(b"\0")
    return hasher.hexdigest()


def _run(command: list[str], cwd: Path) -> None:
    subprocess.run(command, cwd=cwd, check=True)


def _git_head_commit(repo_root: Path) -> str:
    if not (repo_root / ".git").exists():
        return ""
    result = subprocess.run(
        ["git", "-C", str(repo_root), "rev-parse", "HEAD"],
        check=False,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def write_ui_build_record(repo_root: Path, ui_dir: Path, static_dir: Path) -> None:
    """Write the UI build record for the assets now in ``static_dir``.

    The server compares it with the packaged assets to report
    ``assets_verified``. The Pi image build calls this through
    ``--record-only`` after it syncs its own UI build.
    """
    ui_source_hash = _hash_tree(
        ui_dir,
        ignore_names={"node_modules", "dist", ".git", ".npm-ci-lock.sha256"},
    )
    static_assets_hash = _hash_tree(static_dir, ignore_names={UI_BUILD_METADATA_FILE})
    git_commit = _git_head_commit(repo_root)
    # Keep this local payload shape in sync with updates.status.runtime_details.py.
    (static_dir / UI_BUILD_METADATA_FILE).write_bytes(
        (
            json.dumps(
                {
                    "ui_source_hash": ui_source_hash,
                    "static_assets_hash": static_assets_hash,
                    "git_commit": git_commit,
                },
                sort_keys=True,
            ).encode("utf-8")
            + b"\n"
        )
    )


def verify_ui_build_record(static_dir: Path) -> list[str]:
    """Problems that would make the server report the assets in ``static_dir`` unverified.

    Mirrors ``collect_runtime_details`` on a device, where no UI sources exist:
    the record must name a source hash and match the assets byte for byte.
    """
    if not (static_dir / "index.html").is_file():
        return [f"missing {static_dir / 'index.html'}"]
    record_path = static_dir / UI_BUILD_METADATA_FILE
    try:
        record = json.loads(record_path.read_bytes())
    except FileNotFoundError:
        return [f"missing UI build record {record_path}"]
    except (OSError, ValueError) as exc:
        return [f"unreadable UI build record {record_path}: {exc}"]
    if not isinstance(record, dict):
        return [f"UI build record {record_path} is not a JSON object"]
    problems: list[str] = []
    if (
        not isinstance(record.get("ui_source_hash"), str)
        or not record["ui_source_hash"]
    ):
        problems.append(f"UI build record {record_path} has no ui_source_hash")
    actual = _hash_tree(static_dir, ignore_names={UI_BUILD_METADATA_FILE})
    if record.get("static_assets_hash") != actual:
        problems.append(
            f"UI build record {record_path} does not match the assets "
            f"(recorded {record.get('static_assets_hash')!r}, actual {actual!r})"
        )
    return problems


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Build and sync the UI static assets into the server package."
    )
    parser.add_argument(
        "--skip-npm-ci",
        action="store_true",
        help="Force-skip npm ci even if the lock file hash changed.",
    )
    parser.add_argument(
        "--skip-typecheck",
        action="store_true",
        help="Skip npm run typecheck (useful when CI already validates types).",
    )
    parser.add_argument(
        "--record-only",
        action="store_true",
        help="Do not build: write the UI build record for the assets already in the server package.",
    )
    parser.add_argument(
        "--verify",
        type=Path,
        metavar="STATIC_DIR",
        help="Do not build: exit 1 unless STATIC_DIR holds index.html and a matching build record.",
    )
    args = parser.parse_args(argv)

    repo_root = Path(__file__).resolve().parents[1]
    ui_dir = repo_root / "apps" / "ui"
    dist_dir = ui_dir / "dist"
    static_dir = repo_root / "apps" / "server" / "vibesensor" / "static"
    if args.verify is not None:
        problems = verify_ui_build_record(args.verify)
        for problem in problems:
            print(problem, file=sys.stderr)
        if problems:
            raise SystemExit(1)
        print(f"Verified UI build record in {args.verify}")
        return
    if args.record_only:
        write_ui_build_record(repo_root, ui_dir, static_dir)
        print(f"Wrote UI build record for {static_dir}")
        return
    bootstrap_cmd = [
        "node",
        str(repo_root / "tools" / "ui" / "ensure_ui_bootstrap.mjs"),
    ]
    if args.skip_npm_ci:
        bootstrap_cmd.append("--skip-npm-ci")
    _run(bootstrap_cmd, cwd=ui_dir)
    if not args.skip_typecheck:
        _run(["npm", "run", "typecheck"], cwd=ui_dir)
    _run(["npm", "run", "build"], cwd=ui_dir)

    shutil.rmtree(static_dir, ignore_errors=True)
    static_dir.mkdir(parents=True, exist_ok=True)
    shutil.copytree(dist_dir, static_dir, dirs_exist_ok=True)
    write_ui_build_record(repo_root, ui_dir, static_dir)
    print(f"Synced {dist_dir} -> {static_dir}")


if __name__ == "__main__":
    main()
