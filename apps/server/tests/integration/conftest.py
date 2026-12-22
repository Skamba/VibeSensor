"""Fixtures shared by the integration tests."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

# Its bare asserts then say what failed, as a test's do.
pytest.register_assert_rewrite("benchmark_checks")

from vibesensor.history.history_db import HistoryDB  # noqa: E402


@pytest.fixture
def history_db(tmp_path: Path) -> Iterator[HistoryDB]:
    db = HistoryDB(tmp_path / "history.db")
    yield db
    db.close()
