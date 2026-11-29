"""In-process liveness watchdog: end a server that is running but no longer working.

systemd restarts the server when the process exits (``Restart=on-failure``), but
a process whose event loop is blocked, or whose processing loop is stuck in a
call that never returns, stays "active (running)" and nothing restarts it.

The watchdog is a thread, so it keeps running while the event loop does not. It
reads a few counters that a working server keeps advancing. When one of them has
not moved for ``stall_timeout_s`` it writes every thread's stack to stderr (the
journal) and ends the process with a non-zero status.

Why not systemd's ``WatchdogSec``: a unit file changes only when an operator
reinstalls the root side, and both A/B slots run under the same unit. A unit
with ``WatchdogSec`` would kill, every interval, any older release in the other
slot that does not send the keep-alive. This watchdog ships in the wheel and
needs nothing from the unit. It cannot see a process that is stopped as a whole
or stuck in native code that holds the interpreter lock; the Pi's hardware
watchdog covers a machine that hangs.
"""

from __future__ import annotations

import faulthandler
import sys
import threading
import time
from collections.abc import Callable, Mapping

import anyio

from vibesensor.app.process_exit import ExitProcess

__all__ = ["LivenessWatchdog", "LoopHeartbeat"]

STALL_TIMEOUT_S = 120.0
"""How long a liveness counter may stand still.

Far above anything a working server does: the event loop runs callbacks of a
few milliseconds, and the processing loop's longest planned pause is its 5 s
failure backoff.
"""

CHECK_INTERVAL_S = 5.0
HEARTBEAT_INTERVAL_S = 1.0


class LoopHeartbeat:
    """A counter the event loop advances once a second while it is turning."""

    __slots__ = ("count",)

    def __init__(self) -> None:
        self.count = 0

    async def run(self) -> None:
        while True:
            self.count += 1
            await anyio.sleep(HEARTBEAT_INTERVAL_S)


class LivenessWatchdog:
    """Thread that ends the process when a liveness counter stops advancing.

    *signals* maps a name (for the log) to a callable returning the counter's
    current value; any change counts as progress.
    """

    __slots__ = (
        "_check_interval_s",
        "_exit_process",
        "_last_change",
        "_last_check",
        "_monotonic",
        "_signals",
        "_stall_timeout_s",
        "_stop",
        "_thread",
    )

    def __init__(
        self,
        *,
        signals: Mapping[str, Callable[[], int]],
        exit_process: ExitProcess,
        stall_timeout_s: float = STALL_TIMEOUT_S,
        check_interval_s: float = CHECK_INTERVAL_S,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._signals = dict(signals)
        self._exit_process = exit_process
        self._stall_timeout_s = stall_timeout_s
        self._check_interval_s = check_interval_s
        self._monotonic = monotonic
        self._last_change: dict[str, tuple[int, float]] = {}
        self._last_check: float | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def stalled_signal(self) -> str | None:
        """Sample every counter once; return the first that stood still too long.

        A check that itself comes far too late means the whole process was
        paused (a suspended machine, a stopped process), not that the server
        hung: every counter then gets a fresh ``stall_timeout_s``.
        """
        now = self._monotonic()
        paused = (
            self._last_check is not None and now - self._last_check > 3 * self._check_interval_s
        )
        self._last_check = now
        stalled: str | None = None
        for name, read in self._signals.items():
            value = read()
            previous = self._last_change.get(name)
            if previous is None or previous[0] != value or paused:
                self._last_change[name] = (value, now)
            elif stalled is None and now - previous[1] >= self._stall_timeout_s:
                stalled = name
        return stalled

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()
        self._last_change.clear()
        self._last_check = None
        self._thread = threading.Thread(
            target=self._watch,
            name="liveness-watchdog",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        """Stop watching; shutdown is allowed to take as long as it needs."""
        thread, self._thread = self._thread, None
        if thread is None:
            return
        self._stop.set()
        thread.join()

    def _watch(self) -> None:
        while not self._stop.wait(self._check_interval_s):
            stalled = self.stalled_signal()
            if stalled is not None:
                # Where every thread is stuck, for the journal.
                faulthandler.dump_traceback(file=sys.stderr, all_threads=True)
                self._exit_process(
                    f"Liveness watchdog: {stalled} made no progress "
                    f"for {self._stall_timeout_s:.0f} s"
                )
                return
