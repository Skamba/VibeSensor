"""Shared fixtures for the web route tests."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from vibesensor.history.history_db import HistoryDB


@pytest.fixture
def history_db(tmp_path: Path) -> Iterator[HistoryDB]:
    """A real HistoryDB at ``tmp_path / "history.db"``, closed after the test."""
    db = HistoryDB(tmp_path / "history.db")
    try:
        yield db
    finally:
        db.close()
