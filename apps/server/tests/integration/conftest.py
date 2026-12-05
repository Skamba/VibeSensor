"""Fixtures shared by the integration tests."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from vibesensor.history.history_db import HistoryDB


@pytest.fixture
def history_db(tmp_path: Path) -> Iterator[HistoryDB]:
    db = HistoryDB(tmp_path / "history.db")
    yield db
    db.close()
