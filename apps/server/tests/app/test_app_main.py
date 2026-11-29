"""CLI/bootstrap main-entry coverage for the configured port and reload wiring."""

from __future__ import annotations

import errno
import logging
import os
from argparse import Namespace
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest

from vibesensor.common.process_settings import CONFIG_PATH_ENV


def _runtime_app(port: int):
    return SimpleNamespace(
        state=SimpleNamespace(
            runtime=SimpleNamespace(
                config=SimpleNamespace(server=SimpleNamespace(host="0.0.0.0", port=port)),
            ),
        ),
    )


def _loaded_config(*, host: str, port: int) -> SimpleNamespace:
    return SimpleNamespace(
        server=SimpleNamespace(host=host, port=port),
        logging=SimpleNamespace(app_log_path=None),
    )


def _run_with_restored_root_logging(callable_obj: Callable[[], None]) -> None:
    root_logger = logging.getLogger()
    original_handlers = list(root_logger.handlers)
    original_level = root_logger.level
    try:
        callable_obj()
    finally:
        for handler in list(root_logger.handlers):
            root_logger.removeHandler(handler)
            if handler not in original_handlers:
                handler.close()
        for handler in original_handlers:
            if handler not in root_logger.handlers:
                root_logger.addHandler(handler)
        root_logger.setLevel(original_level)


def _run_main(
    monkeypatch,
    *,
    port: int,
    fail_port: int | None = None,
    calls: list[int] | None = None,
) -> list[int]:
    """Shared harness: patch app_module, call ``main()``, return recorded port calls."""
    from vibesensor.app import serve as app_module

    monkeypatch.setattr(
        app_module.argparse.ArgumentParser,
        "parse_args",
        lambda self: Namespace(config=None, reload=False),
    )
    monkeypatch.setattr(
        app_module,
        "load_config",
        lambda config_path=None: _loaded_config(host="0.0.0.0", port=port),
    )
    monkeypatch.setattr(app_module, "export_config_path_env", lambda config_path: None)
    calls = [] if calls is None else calls

    class FakeGranian:
        def __init__(self, *args, **kwargs):
            calls.append(kwargs["port"])
            if fail_port is not None and kwargs["port"] == fail_port:
                raise OSError(errno.EACCES, "permission denied")

        def serve(self) -> None:
            return None

    monkeypatch.setattr(app_module, "Granian", FakeGranian)
    monkeypatch.setattr(app_module, "_granian_loop", lambda: "uvloop")
    _run_with_restored_root_logging(app_module.main)
    return calls


@pytest.mark.parametrize("port", [80, 9000])
def test_main_serves_on_the_configured_port(monkeypatch, port) -> None:
    assert _run_main(monkeypatch, port=port) == [port]


@pytest.mark.parametrize("port", [80, 9000])
def test_main_fails_when_the_configured_port_cannot_be_bound(monkeypatch, port) -> None:
    """No silent move to another port: the bind error ends the server."""
    calls: list[int] = []
    with pytest.raises(OSError, match="permission denied"):
        _run_main(monkeypatch, port=port, fail_port=port, calls=calls)
    assert calls == [port]


def test_create_app_from_env_uses_exported_config_path(monkeypatch) -> None:
    from vibesensor.app import bootstrap as app_module

    config_path = Path("apps/server/config.dev.yaml")
    monkeypatch.setenv(CONFIG_PATH_ENV, str(config_path))
    seen: list[Path | None] = []
    monkeypatch.setattr(
        app_module,
        "create_app",
        lambda config_path=None: seen.append(config_path) or "app-object",
    )

    assert app_module.create_app_from_env() == "app-object"
    assert seen == [config_path]


def test_main_reload_uses_factory_target(monkeypatch, tmp_path) -> None:
    from vibesensor.app import serve as app_module

    config_path = tmp_path / "config.dev.yaml"
    monkeypatch.setattr(
        app_module.argparse.ArgumentParser,
        "parse_args",
        lambda self: Namespace(config=config_path, reload=True),
    )
    monkeypatch.setattr(
        app_module,
        "load_config",
        lambda config_path=None: _loaded_config(host="127.0.0.1", port=8000),
    )
    calls: list[tuple[object, dict[str, object]]] = []

    class FakeGranian:
        def __init__(self, *args, **kwargs):
            calls.append((args[0], kwargs))

        def serve(self) -> None:
            return None

    monkeypatch.setattr(app_module, "Granian", FakeGranian)
    monkeypatch.setattr(app_module, "_granian_loop", lambda: "uvloop")

    _run_with_restored_root_logging(app_module.main)

    target, kwargs = calls[0]
    assert target == "vibesensor.app.bootstrap:create_app_from_env"
    assert kwargs["address"] == "127.0.0.1"
    assert kwargs["port"] == 8000
    assert kwargs["reload"] is True
    assert kwargs["factory"] is True
    assert os.environ[CONFIG_PATH_ENV] == str(config_path.resolve())
