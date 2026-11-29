"""Ending the server process on purpose, so the service manager starts a fresh one."""

from __future__ import annotations

import logging
import os
from collections.abc import Callable

__all__ = ["RESTART_EXIT_CODE", "ExitProcess", "exit_process_for_restart"]

LOGGER = logging.getLogger(__name__)

ExitProcess = Callable[[str], None]
"""Ends the process; the argument says why (for the log)."""

RESTART_EXIT_CODE = 1
"""Non-zero, so the Granian supervisor exits non-zero as well and systemd
(``Restart=on-failure``) starts the server again."""


def exit_process_for_restart(reason: str) -> None:
    """Log *reason* and end the process at once.

    ``os._exit`` and not ``sys.exit``: callers are a task of the serving event
    loop, where ``SystemExit`` would only end that task, or the watchdog thread
    of a server whose loop no longer runs. Nothing is drained: raw capture is
    checkpointed and a run cut off here is recovered at the next start, like
    after a power cut.
    """
    LOGGER.critical("%s; exiting so the service manager restarts the server.", reason)
    logging.shutdown()
    os._exit(RESTART_EXIT_CODE)
