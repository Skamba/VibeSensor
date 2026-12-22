"""The app's lifespan: a failed start is cleaned up and shutdown closes the history DB last."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from fastapi import FastAPI

from vibesensor.analysis.post_analysis import PostAnalysisWorker
from vibesensor.app.bootstrap import create_app
from vibesensor.app.lifecycle import LifecycleManager
from vibesensor.history.history_db import HistoryDB


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    monkeypatch.setenv("VIBESENSOR_SERVE_STATIC", "0")
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        yaml.safe_dump({"storage": {"history_db_path": str(tmp_path / "history.db")}}),
        encoding="utf-8",
    )
    return create_app(config_path=config_path)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "stops"), [(RuntimeError("start failed"), 1), (TypeError("bad wiring"), 0)]
)
async def test_a_failed_start_is_cleaned_up_unless_it_is_a_programmer_error(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch, error: Exception, stops: int
) -> None:
    stop_calls: list[LifecycleManager] = []

    async def _failing_start(self: LifecycleManager) -> None:
        raise error

    async def _stop(self: LifecycleManager) -> None:
        stop_calls.append(self)

    monkeypatch.setattr(LifecycleManager, "start", _failing_start)
    monkeypatch.setattr(LifecycleManager, "stop", _stop)

    with pytest.raises(type(error), match=str(error)):
        async with app.router.lifespan_context(app):
            pass

    assert len(stop_calls) == stops


@pytest.mark.asyncio
async def test_shutdown_waits_for_analysis_before_db_close(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[str] = []
    original_close = HistoryDB.close
    original_wait = PostAnalysisWorker.wait

    async def _no_start(self: LifecycleManager) -> None:
        return None

    def _tracking_close(self: HistoryDB) -> None:
        events.append("db_close")
        original_close(self)

    def _tracking_wait(self: PostAnalysisWorker, timeout_s: float = 30.0) -> bool:
        result = original_wait(self, timeout_s)
        events.append("analysis_wait_done")
        return result

    monkeypatch.setattr(LifecycleManager, "start", _no_start)
    monkeypatch.setattr(HistoryDB, "close", _tracking_close)
    monkeypatch.setattr(PostAnalysisWorker, "wait", _tracking_wait)

    async with app.router.lifespan_context(app):
        pass

    assert events == ["analysis_wait_done", "db_close"]
