"""Wait until a freshly joined uplink can resolve names."""

from __future__ import annotations

import asyncio
import time

from vibesensor.common.exceptions import UpdateTransportError
from vibesensor.updates.models import UpdatePhase
from vibesensor.updates.runner import UpdateCommandExecutor
from vibesensor.updates.status.tracker import UpdateStatusTracker

__all__ = ["wait_for_dns_ready"]

DNS_READY_MIN_WAIT_S = 10.0
DNS_RETRY_INTERVAL_S = 1.0
DNS_PROBE_HOST = "api.github.com"


async def wait_for_dns_ready(
    commands: UpdateCommandExecutor,
    status: UpdateStatusTracker,
    *,
    phase: UpdatePhase,
    subject: str,
    failure_message: str,
) -> None:
    """Probe DNS until it answers; raise ``UpdateTransportError`` once the wait is used up."""

    min_wait_s = DNS_READY_MIN_WAIT_S
    status.log(f"Validating {subject} internet/DNS readiness for at least {int(min_wait_s)}s...")
    probe = f"import socket; socket.getaddrinfo('{DNS_PROBE_HOST}', 443, proto=socket.IPPROTO_TCP)"
    started = time.monotonic()
    attempt = 0
    while True:
        attempt += 1
        result = await commands.run(["python3", "-c", probe], phase=phase, timeout=5)
        if result.returncode == 0:
            status.log(f"DNS probe succeeded on attempt {attempt}")
            return
        if time.monotonic() - started >= min_wait_s:
            break
        await asyncio.sleep(DNS_RETRY_INTERVAL_S)
    raise UpdateTransportError(
        failure_message,
        phase=phase,
        detail=(
            f"Waited at least {int(min_wait_s)} seconds for DNS resolution ({DNS_PROBE_HOST}) "
            f"before starting the updater. Last probe error: {result.failure_reason}"
        ),
    )
