from __future__ import annotations

import asyncio
import os
from collections.abc import Iterator
from contextlib import contextmanager

from vibesensor.common.command_result import CommandResult
from vibesensor.common.exceptions import UpdateTransportError
from vibesensor.updates.models import UpdatePhase
from vibesensor.updates.nmcli_output import nmcli_terse_fields
from vibesensor.updates.runner import (
    NMCLI_TIMEOUT_S,
    UpdateCommandExecutor,
)
from vibesensor.updates.status.tracker import UpdateStatusTracker

UPLINK_CONNECTION_NAME = "VibeSensor-Uplink"
UPLINK_CONNECT_WAIT_S = 30
UPLINK_CONNECT_RETRIES = 3
UPLINK_RESCAN_DELAY_S = 2.0
UPLINK_FALLBACK_DNS = "1.1.1.1,1.0.0.1"

_PASSWD_FILE_DIR = "/dev/shm"


def ssid_security_modes(scan_output: str, ssid: str) -> set[str]:
    """Return the advertised security modes for the matching SSID in nmcli output."""

    modes: set[str] = set()
    target = ssid.strip()
    if not target:
        return modes
    for line in scan_output.splitlines():
        fields = nmcli_terse_fields(line.strip())
        if len(fields) != 2:
            continue
        candidate_ssid, security = fields
        if candidate_ssid.strip() != target:
            continue
        sec = security.strip()
        if sec and sec != "--":
            modes.add(sec)
    return modes


def psk_passwd_file(password: str) -> str:
    """Return nmcli ``passwd-file`` contents that supply *password* as the Wi-Fi PSK.

    nmcli unescapes backslashes in the value and strips unescaped leading and
    trailing whitespace, so backslashes, whitespace and control characters are
    written as octal escapes.
    """

    escaped = "".join(
        f"\\{ord(char):03o}" if char == "\\" or ord(char) <= 0x20 or ord(char) == 0x7F else char
        for char in password
    )
    return f"802-11-wireless-security.psk:{escaped}\n"


@contextmanager
def in_memory_passwd_file(password: str) -> Iterator[str]:
    """Yield a path from which root's nmcli reads *password* as a ``passwd-file``.

    The password must stay off command lines, which any local user can read in
    /proc/<pid>/cmdline, and off the SD card. It goes into an unnamed 0600 file
    in RAM (``O_TMPFILE`` on the /dev/shm tmpfs) that exists only as a
    descriptor of this process; the path is that descriptor under /proc, which
    only this user and root can open. Older root-side helpers already allow
    ``nmcli connection up ... passwd-file <path>``, so this needs no new root
    command. The current allowlist accepts the path only when ``<pid>`` is the
    process that sent the request (this one, which also talks to the helper).
    """

    fd = os.open(_PASSWD_FILE_DIR, os.O_TMPFILE | os.O_RDWR | os.O_CLOEXEC, 0o600)
    try:
        os.write(fd, psk_passwd_file(password).encode())
        yield f"/proc/{os.getpid()}/fd/{fd}"
    finally:
        os.close(fd)


class UpdateWifiUplink:
    """Create and join the temporary Wi-Fi uplink for one update."""

    __slots__ = ("_commands", "_status", "_wifi_ifname")

    def __init__(
        self,
        *,
        commands: UpdateCommandExecutor,
        status: UpdateStatusTracker,
        wifi_ifname: str,
    ) -> None:
        self._commands = commands
        self._status = status
        self._wifi_ifname = wifi_ifname

    async def connect(self, ssid: str, password: str) -> None:
        """Make a fresh uplink profile for *ssid* and bring it up.

        nmcli reads a password from a ``passwd-file``; NetworkManager then
        stores it in the root-only uplink profile.
        """

        if not password:
            await self._refuse_secured_network(ssid)
        await self._delete_stale_profiles()
        await self._create_profile(ssid, secured=bool(password))
        if not password:
            await self._bring_up(ssid)
            return
        with in_memory_passwd_file(password) as passwd_file:
            await self._bring_up(ssid, "passwd-file", passwd_file)

    async def _refuse_secured_network(self, ssid: str) -> None:
        """Reject a missing password when the scan shows that *ssid* needs one."""

        scan = await self._scan("SSID,SECURITY")
        modes = ssid_security_modes(scan.stdout, ssid) if scan.returncode == 0 else set()
        if modes:
            raise _connect_error(
                "Wi-Fi password required for secured network",
                f"SSID '{ssid}' advertises security: {', '.join(sorted(modes))}",
            )

    async def _delete_stale_profiles(self) -> None:
        profiles = await self._nmcli("-t", "-f", "UUID,NAME", "connection", "show")
        if profiles.returncode != 0:
            return
        for line in profiles.stdout.splitlines():
            uuid, _, name = line.partition(":")
            if uuid and nmcli_terse_fields(name) == [UPLINK_CONNECTION_NAME]:
                await self._nmcli("connection", "delete", "uuid", uuid)

    async def _create_profile(self, ssid: str, *, secured: bool) -> None:
        created = await self._nmcli(
            *("connection", "add", "type", "wifi", "ifname", self._wifi_ifname),
            *("con-name", UPLINK_CONNECTION_NAME, "autoconnect", "no", "ssid", ssid),
        )
        if created.returncode != 0:
            raise _connect_error("Failed to create uplink connection", created.stderr)
        configured = await self._nmcli(
            *("connection", "modify", UPLINK_CONNECTION_NAME, "autoconnect", "no"),
            *("ipv4.method", "auto", "ipv4.ignore-auto-dns", "yes"),
            *("ipv4.dns", UPLINK_FALLBACK_DNS, "ipv6.method", "ignore"),
            *(("wifi-sec.key-mgmt", "wpa-psk") if secured else ()),
        )
        if configured.returncode != 0:
            await self._nmcli("connection", "delete", UPLINK_CONNECTION_NAME)
            raise _connect_error("Failed to configure uplink", configured.stderr)

    async def _bring_up(self, ssid: str, *passwd_args: str) -> None:
        """Activate the profile, rescanning and retrying while the scan misses *ssid*."""

        for attempt in range(1, UPLINK_CONNECT_RETRIES + 1):
            if attempt > 1:
                self._status.log(
                    f"SSID '{ssid}' not found on connect attempt {attempt - 1}; "
                    "rescanning and retrying"
                )
                await self._scan("SSID,SIGNAL,CHAN,FREQ")
                await asyncio.sleep(UPLINK_RESCAN_DELAY_S)
            result = await self._nmcli(
                *("--wait", str(UPLINK_CONNECT_WAIT_S)),
                *("connection", "up", UPLINK_CONNECTION_NAME, *passwd_args),
                timeout=UPLINK_CONNECT_WAIT_S + 10.0,
            )
            if result.returncode == 0:
                return
            if "No network with SSID" not in result.stderr:
                break
        raise _connect_error(f"Failed to connect to Wi-Fi '{ssid}'", result.stderr)

    async def _scan(self, fields: str) -> CommandResult:
        return await self._nmcli(
            *("-t", "-f", fields, "dev", "wifi", "list"),
            *("ifname", self._wifi_ifname, "--rescan", "yes"),
        )

    async def _nmcli(self, *args: str, timeout: float = NMCLI_TIMEOUT_S) -> CommandResult:
        return await self._commands.run(
            ["nmcli", *args],
            phase=UpdatePhase.connecting_wifi,
            timeout=timeout,
            privileged=True,
        )


def _connect_error(message: str, detail: str) -> UpdateTransportError:
    return UpdateTransportError(message, phase=UpdatePhase.connecting_wifi, detail=detail)
