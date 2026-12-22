"""``create_app()``: what it serves, and that it runs the lifecycle around serving."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from fastapi.testclient import TestClient

from vibesensor.app import bootstrap


@pytest.fixture
def config_path(tmp_path: Path) -> Path:
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump({"storage": {"history_db_path": str(tmp_path / "history.db")}}))
    return path


def test_create_app_serves_the_routes_between_lifecycle_start_and_stop(
    config_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_state,
) -> None:
    calls: list[str] = []

    class _FakeLifecycleManager:
        def __init__(self, **_kwargs: object) -> None: ...

        async def start(self) -> None:
            calls.append("start")

        async def stop(self) -> None:
            calls.append("stop")

    monkeypatch.setenv("VIBESENSOR_SERVE_STATIC", "0")
    monkeypatch.setattr(
        bootstrap,
        "build_runtime",
        lambda _config: SimpleNamespace(lifecycle=SimpleNamespace(), web=fake_state),
    )
    monkeypatch.setattr(bootstrap, "LifecycleManager", _FakeLifecycleManager)

    with TestClient(bootstrap.create_app(config_path=config_path)) as client:
        assert calls == ["start"]
        assert client.get("/api/health").json()["status"] == "ok"
        assert client.get("/api/settings/language").json() == {"language": "en"}
        assert client.get("/api/history").json() == {"runs": []}

    assert calls == ["start", "stop"]


def test_create_app_reports_missing_static_build_clearly(
    config_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("VIBESENSOR_SERVE_STATIC", raising=False)
    monkeypatch.setattr(bootstrap, "_PACKAGE_DIR", tmp_path)

    with pytest.raises(RuntimeError, match="UI not built"):
        bootstrap.create_app(config_path=config_path)
