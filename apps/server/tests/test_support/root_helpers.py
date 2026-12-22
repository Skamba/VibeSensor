"""Load the root-side helper scripts (``apps/server/root-helpers/``) in tests.

On a device these run as root from the root-owned copy in
``/usr/local/lib/vibesensor``; tests load them straight from the source tree.
"""

from __future__ import annotations

from types import ModuleType

from _paths import SERVER_ROOT

from test_support.scripts import load_script

__all__ = ["ROOT_HELPERS_DIR", "load_root_helper"]

ROOT_HELPERS_DIR = SERVER_ROOT / "root-helpers"


def load_root_helper(name: str) -> ModuleType:
    """Import ``root-helpers/<name>`` as a module."""
    return load_script(ROOT_HELPERS_DIR / name)
