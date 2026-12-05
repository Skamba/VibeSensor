"""Shared test fixtures and helpers for the vibesensor test suite.

Plain helper functions / assertion utilities live in dedicated
``_*_test_helpers.py`` modules so they can be imported unambiguously even
when sub-directory ``conftest.py`` files exist (which shadow this module in
``sys.modules``).
"""

from __future__ import annotations

import ipaddress
import os
import socket
from collections.abc import Iterator

import pytest

# Rewrite the shared helpers' asserts as pytest does a test's, before any of them is
# imported: a bare assert in a helper then says what failed instead of nothing.
pytest.register_assert_rewrite("test_support")

from test_support.web_state import FakeState  # noqa: E402

from vibesensor.history.history_db import HistoryDB  # noqa: E402


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--shard",
        metavar="INDEX/COUNT",
        help="Run only shard INDEX (1-based) of COUNT: every COUNT-th selected test in "
        "node-id order. CI splits a suite across parallel jobs with it.",
    )


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Keep this shard's tests; together the shards run every selected test once.

    Node-id order (not collection order, which pytest-randomly shuffles) makes
    every job and every xdist worker agree on the split.
    """
    shard = config.getoption("shard")
    if shard is None:
        return
    index_text, _, count_text = shard.partition("/")
    if not (index_text.isdigit() and count_text.isdigit()) or not (
        1 <= int(index_text) <= int(count_text)
    ):
        raise pytest.UsageError(f"--shard={shard}: expected INDEX/COUNT with 1 <= INDEX <= COUNT")
    index, count = int(index_text), int(count_text)
    by_node_id = sorted(items, key=lambda item: item.nodeid)
    kept = {id(item) for item in by_node_id[index - 1 :: count]}
    config.hook.pytest_deselected(items=[item for item in items if id(item) not in kept])
    items[:] = [item for item in items if id(item) in kept]


@pytest.fixture(autouse=True, scope="session")
def _isolate_git_environment() -> Iterator[None]:
    """Drop inherited ``GIT_*`` variables so tests that run git use their own repos.

    Under a git hook or ``git rebase -x``, variables such as ``GIT_DIR`` point at the
    developer's repository, and a test's ``git -C <tmp>`` would modify it instead.
    """
    with pytest.MonkeyPatch.context() as mp:
        for name in [key for key in os.environ if key.startswith("GIT_")]:
            mp.delenv(name)
        yield


@pytest.fixture(autouse=True, scope="session")
def _no_inherited_proxy() -> Iterator[None]:
    """Drop inherited proxy variables, so a request a test lets out goes direct.

    A proxy on loopback would otherwise carry it past ``_refuse_outside_network``.
    """
    with pytest.MonkeyPatch.context() as mp:
        for name in [key for key in os.environ if key.lower().endswith("_proxy")]:
            mp.delenv(name)
        yield


def _is_local_host(host: object) -> bool:
    if host is None or host in ("", b"", "localhost", b"localhost"):
        return True
    text = host.decode() if isinstance(host, bytes) else str(host)
    try:
        address = ipaddress.ip_address(text.split("%", 1)[0])
    except ValueError:
        return False
    return address.is_loopback or address.is_unspecified


@pytest.fixture(autouse=True)
def _refuse_outside_network() -> Iterator[None]:
    """Fail a test that resolves or connects to anything but this machine.

    A unit test that reaches a real service (GitHub, DNS) is slow, flaky and
    can pass for the wrong reason. Code under test may swallow the refusal, so
    each attempt is also recorded and fails the test when it ends.
    """
    attempts: list[str] = []
    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex
    original_getaddrinfo = socket.getaddrinfo

    def _refuse(what: str) -> OSError:
        attempts.append(what)
        return OSError(f"test tried to reach the network: {what}")

    def _checked_address(sock: socket.socket, address: object) -> None:
        if sock.family in (socket.AF_INET, socket.AF_INET6) and isinstance(address, tuple):
            if not _is_local_host(address[0]):
                raise _refuse(f"connect {address[0]}:{address[1]}")

    def _connect(self: socket.socket, address: object) -> None:
        _checked_address(self, address)
        return original_connect(self, address)  # type: ignore[arg-type]

    def _connect_ex(self: socket.socket, address: object) -> int:
        _checked_address(self, address)
        return original_connect_ex(self, address)  # type: ignore[arg-type]

    def _getaddrinfo(host: object, *args: object, **kwargs: object) -> object:
        if not _is_local_host(host):
            raise _refuse(f"resolve {host}")
        return original_getaddrinfo(host, *args, **kwargs)  # type: ignore[arg-type]

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(socket.socket, "connect", _connect)
        mp.setattr(socket.socket, "connect_ex", _connect_ex)
        mp.setattr(socket, "getaddrinfo", _getaddrinfo)
        yield
    if attempts:
        pytest.fail(f"test reached outside this machine: {', '.join(attempts)}", pytrace=False)


@pytest.fixture(autouse=True)
def _close_history_dbs() -> Iterator[None]:
    """Close every ``HistoryDB`` a test opened, when the test ends.

    Many tests open a database on ``tmp_path`` and drop it; one held in a reference
    cycle stayed open until a later garbage collection, whose ``ResourceWarning``
    landed on an unrelated test. ``filterwarnings`` makes such a warning an error.
    """
    opened: list[HistoryDB] = []
    original_init = HistoryDB.__init__

    def _tracking_init(self: HistoryDB, *args: object, **kwargs: object) -> None:
        original_init(self, *args, **kwargs)  # type: ignore[arg-type]
        opened.append(self)

    # Its own MonkeyPatch, not the ``monkeypatch`` fixture: a test's patches are
    # then undone before the test's other fixtures are torn down, as usual.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(HistoryDB, "__init__", _tracking_init)
        yield
    for db in opened:
        db.close()


# ---------------------------------------------------------------------------
# Shared API test helpers
# ---------------------------------------------------------------------------


@pytest.fixture
def fake_state() -> FakeState:
    """Return a fresh ``FakeState`` for each test."""
    state = FakeState()
    # Health endpoints read a dedicated recorder health payload, not status().
    state.run_recorder.health_snapshot.return_value = {
        "write_error": None,
        "analysis_in_progress": False,
        "analysis_queue_depth": 0,
        "analysis_queue_max_depth": 0,
        "analysis_active_run_id": None,
        "analysis_started_at": None,
        "analysis_elapsed_s": None,
        "analysis_queue_oldest_age_s": None,
        "analyzing_run_count": 0,
        "analyzing_oldest_age_s": None,
        "samples_written": 0,
        "samples_dropped": 0,
        "last_completed_run_id": None,
        "last_completed_run_error": None,
    }
    return state
