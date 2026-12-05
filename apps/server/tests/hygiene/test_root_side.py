"""The root-side manifest: release digest, installer stamp, and the server's check."""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest
from _paths import REPO_ROOT, SERVER_ROOT

from vibesensor.common.root_side import (
    ROOT_SIDE_DIGEST,
    inspect_root_side,
    root_side_manifest,
)
from vibesensor.updates.firmware.esp_serial import GPSD_USB_IDS

_INSTALLER = SERVER_ROOT / "scripts" / "install_systemd_units.sh"
_IMAGE_VALIDATION = REPO_ROOT / "infra/pi-image/pi-gen/lib/image_validation.sh"


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def test_release_digest_matches_the_root_side_tree() -> None:
    actual = _digest(root_side_manifest(SERVER_ROOT))

    assert actual == ROOT_SIDE_DIGEST, (
        "root-helpers/, scripts/ or systemd/ changed: set ROOT_SIDE_DIGEST in "
        f"vibesensor/common/root_side.py to {actual!r}. Devices need the root side "
        "reinstalled for this release (docs/operational-runbooks.md)."
    )


def test_esp_auto_detect_skips_exactly_the_usb_chips_the_gps_rules_give_gpsd() -> None:
    rules = (SERVER_ROOT / "systemd/61-vibesensor-gps.rules").read_text(encoding="utf-8")
    pairs = re.findall(
        r'ATTRS\{idVendor\}=="([0-9a-f]{4})", ATTRS\{idProduct\}=="([0-9a-f]{4})"', rules
    )

    assert len(pairs) == rules.count("idVendor")  # every rule line parsed
    assert {(int(vid, 16), int(pid, 16)) for vid, pid in pairs} == GPSD_USB_IDS


def test_manifest_matches_the_shell_pipeline_the_installer_and_operators_use() -> None:
    shell = subprocess.run(
        [
            "bash",
            "-c",
            "find root-helpers scripts systemd -maxdepth 1 -type f -exec sha256sum {} + "
            "| LC_ALL=C sort",
        ],
        cwd=SERVER_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )

    assert shell.stdout == root_side_manifest(SERVER_ROOT)


@pytest.mark.parametrize(
    ("unit", "stamp_text", "state"),
    [
        pytest.param(False, None, "not_installed", id="dev-or-docker"),
        pytest.param(True, None, "outdated", id="stamp-missing"),
        pytest.param(True, "old manifest\n", "outdated", id="other-release"),
    ],
)
def test_inspect_root_side_states(
    tmp_path: Path, unit: bool, stamp_text: str | None, state: str
) -> None:
    server_unit = tmp_path / "vibesensor.service"
    stamp = tmp_path / "root-side.sha256"
    if unit:
        server_unit.touch()
    if stamp_text is not None:
        stamp.write_text(stamp_text)

    status = inspect_root_side(server_unit=server_unit, stamp=stamp)

    assert status.state == state
    assert status.expected_digest == ROOT_SIDE_DIGEST
    assert status.installed_digest == (None if stamp_text is None else _digest(stamp_text))


def _write_executable(path: Path, text: str) -> None:
    path.write_text(text)
    path.chmod(0o755)


@dataclass(frozen=True)
class _SandboxInstall:
    result: subprocess.CompletedProcess[str]
    server: Path
    helper_dir: Path
    unit_dir: Path
    journald_dropin: Path
    watchdog_dropin: Path
    systemctl_log: Path
    helper_dir_gaps: Path
    """Lists each mv after which the helper directory did not exist."""


def _install_in_sandbox(
    tmp_path: Path,
    *,
    skip_service_start: str,
    first_boot_done: bool = False,
    installed_helpers: dict[str, str] | None = None,
) -> _SandboxInstall:
    """Run install_systemd_units.sh against a sandbox.

    The copy only points /usr/local/lib/vibesensor, /etc/systemd/system, the
    journald and watchdog drop-ins, the sudoers entry, cloud-init's
    boot-finished marker and the system python3 at the sandbox; id, systemctl
    (which logs its calls), journalctl, udevadm, sync, and install's root
    ownership are stubbed, and mv records whether the helper directory exists
    after each move. *installed_helpers* is the helper directory an earlier
    install left (file name to content).
    """

    helper_dir = tmp_path / "usr-local-lib-vibesensor"
    if installed_helpers is not None:
        helper_dir.mkdir()
        for name, content in installed_helpers.items():
            (helper_dir / name).write_text(content)
    unit_dir = tmp_path / "etc-systemd-system"
    unit_dir.mkdir()
    journald_dropin = tmp_path / "etc-systemd-journald.conf.d/90-vibesensor.conf"
    watchdog_dropin = tmp_path / "etc-systemd-system.conf.d/90-vibesensor-watchdog.conf"
    server = tmp_path / "apps/server"
    for dirname in ("root-helpers", "systemd"):
        (server / dirname).mkdir(parents=True)
        for source in (SERVER_ROOT / dirname).iterdir():
            if source.is_file():
                (server / dirname / source.name).write_bytes(source.read_bytes())
    (server / "scripts").mkdir()
    for source in (SERVER_ROOT / "scripts").iterdir():
        if source.is_file() and source != _INSTALLER:
            (server / "scripts" / source.name).write_bytes(source.read_bytes())
    installer = _INSTALLER.read_text()
    for real, sandboxed in (
        ("/usr/local/lib/vibesensor", str(helper_dir)),
        ("UNIT_DIR=/etc/systemd/system", f"UNIT_DIR={unit_dir}"),
        ("/etc/systemd/journald.conf.d/90-vibesensor.conf", str(journald_dropin)),
        ("/etc/systemd/system.conf.d/90-vibesensor-watchdog.conf", str(watchdog_dropin)),
        ("UDEV_RULES_DIR=/etc/udev/rules.d", f"UDEV_RULES_DIR={tmp_path / 'udev'}"),
        ("/etc/sudoers.d/vibesensor-update", str(tmp_path / "sudoers-vibesensor-update")),
        ("/var/lib/cloud/instance/boot-finished", str(tmp_path / "cloud-boot-finished")),
        ("/usr/bin/python3 -I", f"{sys.executable} -I"),
    ):
        assert real in installer, f"install_systemd_units.sh no longer uses {real}"
        installer = installer.replace(real, sandboxed)
    _write_executable(server / "scripts" / _INSTALLER.name, installer)
    # Stale copies an older install left in scripts/, and a symlink the
    # installer must neither install nor hash.
    (server / "scripts" / "vibesensor_update_sudo.sh").write_text("old\n")
    (server / "root-helpers" / "linked.py").symlink_to(tmp_path / "elsewhere.py")
    stubs = tmp_path / "bin"
    stubs.mkdir()
    _write_executable(stubs / "id", "#!/bin/sh\necho 0\n")
    systemctl_log = tmp_path / "systemctl.log"
    _write_executable(stubs / "systemctl", f'#!/bin/sh\necho "$*" >>"{systemctl_log}"\n')
    for tool in ("journalctl", "udevadm", "sync"):
        _write_executable(stubs / tool, "#!/bin/sh\nexit 0\n")
    helper_dir_gaps = tmp_path / "helper-dir-gaps.log"
    _write_executable(
        stubs / "mv",
        f'#!/bin/sh\n/usr/bin/mv "$@" || exit $?\n'
        f'[ -d "{helper_dir}" ] || echo "mv $*" >>"{helper_dir_gaps}"\n',
    )
    if first_boot_done:
        (tmp_path / "cloud-boot-finished").touch()
    _write_executable(
        stubs / "install",
        '#!/usr/bin/env bash\nargs=()\nwhile [ $# -gt 0 ]; do\n  case "$1" in\n'
        "    -o|-g) shift 2 ;;\n"
        '    *) args+=("$1"); shift ;;\n  esac\ndone\nexec /usr/bin/install "${args[@]}"\n',
    )

    result = subprocess.run(
        ["bash", str(server / "scripts" / _INSTALLER.name), "pi"],
        env={
            "PATH": f"{stubs}{os.pathsep}/usr/bin{os.pathsep}/bin",
            "VIBESENSOR_SKIP_SERVICE_START": skip_service_start,
        },
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return _SandboxInstall(
        result=result,
        server=server,
        helper_dir=helper_dir,
        unit_dir=unit_dir,
        journald_dropin=journald_dropin,
        watchdog_dropin=watchdog_dropin,
        systemctl_log=systemctl_log,
        helper_dir_gaps=helper_dir_gaps,
    )


@pytest.mark.parametrize(
    ("skip_service_start", "first_boot_done"),
    [
        pytest.param("1", False, id="image-build"),
        pytest.param("0", True, id="device-past-first-boot"),
        pytest.param("0", False, id="device-cloud-init-unfinished"),
    ],
)
def test_installer_stamps_the_manifest_the_server_checks(
    tmp_path: Path, skip_service_start: str, first_boot_done: bool
) -> None:
    """Check what install_systemd_units.sh installs and stamps on a fresh system."""

    install = _install_in_sandbox(
        tmp_path, skip_service_start=skip_service_start, first_boot_done=first_boot_done
    )
    result, server, helper_dir, unit_dir = (
        install.result,
        install.server,
        install.helper_dir,
        install.unit_dir,
    )
    journald_dropin, watchdog_dropin, systemctl_log = (
        install.journald_dropin,
        install.watchdog_dropin,
        install.systemctl_log,
    )

    assert result.returncode == 0, result.stderr
    assert not (server / "scripts" / "vibesensor_update_sudo.sh").exists()
    assert sorted(p.name for p in helper_dir.iterdir()) == sorted(
        [p.name for p in (SERVER_ROOT / "root-helpers").iterdir() if p.is_file()]
        + ["root-side.sha256"]
    )
    assert "__SERVICE_USER__" not in (unit_dir / "vibesensor.service").read_text()
    # The journal outlives a power cut.
    assert "\nStorage=persistent\n" in journald_dropin.read_text()
    # A hung Pi resets itself: systemd pings the hardware watchdog.
    assert "\n[Manager]\nRuntimeWatchdogSec=15s\n" in watchdog_dropin.read_text()
    assert (tmp_path / "udev/61-vibesensor-gps.rules").read_bytes() == (
        SERVER_ROOT / "systemd/61-vibesensor-gps.rules"
    ).read_bytes()
    # The stamp is the manifest of the tree the installer ran from (its own
    # sandboxed copy included), so on a device its digest is ROOT_SIDE_DIGEST.
    stamp = helper_dir / "root-side.sha256"
    assert stamp.read_text() == root_side_manifest(server)
    assert "root-helpers/linked.py" not in stamp.read_text()
    assert stamp.stat().st_mode & 0o777 == 0o644
    # cloud-init provisions the first boot only: the image enables the unit that
    # turns it off afterwards, and a device past its first boot turns it off now.
    calls = systemctl_log.read_text().splitlines()
    assert "enable vibesensor-cloud-init-off.service" in calls
    assert ("start vibesensor-cloud-init-off.service" in calls) == first_boot_done


def test_reinstall_replaces_the_helpers_without_ever_removing_their_directory(
    tmp_path: Path,
) -> None:
    """A power cut during a reinstall must not leave the Pi without root helpers.

    Root units run /usr/local/lib/vibesensor/hotspot_nmcli.sh and the privileged
    helper at boot, so the directory has to exist, complete, at every instant.
    """

    install = _install_in_sandbox(
        tmp_path,
        skip_service_start="1",
        installed_helpers={
            "hotspot_nmcli.sh": "#!/bin/sh\n# previous release\n",
            "removed_in_this_release.py": "old\n",
            "root-side.sha256": "old manifest\n",
        },
    )

    assert install.result.returncode == 0, install.result.stderr
    assert not install.helper_dir_gaps.exists(), install.helper_dir_gaps.read_text()
    # The new helpers replaced the old directory as a whole.
    assert sorted(p.name for p in install.helper_dir.iterdir()) == sorted(
        [p.name for p in (SERVER_ROOT / "root-helpers").iterdir() if p.is_file()]
        + ["root-side.sha256"]
    )
    assert (install.helper_dir / "hotspot_nmcli.sh").read_bytes() == (
        SERVER_ROOT / "root-helpers/hotspot_nmcli.sh"
    ).read_bytes()
    assert (install.helper_dir / "root-side.sha256").read_text() == root_side_manifest(
        install.server
    )
    leftovers = [p.name for p in tmp_path.iterdir() if p.name.startswith(install.helper_dir.name)]
    assert leftovers == [install.helper_dir.name]


@pytest.mark.parametrize(
    ("stamp_text", "message"),
    [
        pytest.param("release", "", id="matching"),
        pytest.param(None, "root-side.sha256 (install_systemd_units.sh did not finish)", id="none"),
        pytest.param("old manifest\n", "does not match the app's ROOT_SIDE_DIGEST", id="stale"),
    ],
)
def test_image_validation_requires_the_stamp_the_app_expects(
    tmp_path: Path, stamp_text: str | None, message: str
) -> None:
    site_packages = tmp_path / "opt/VibeSensor/apps/server/.venv/lib/python3.13/site-packages"
    module = site_packages / "vibesensor/common/root_side.py"
    module.parent.mkdir(parents=True)
    module.write_text((SERVER_ROOT / "vibesensor/common/root_side.py").read_text())
    helper_dir = tmp_path / "usr/local/lib/vibesensor"
    helper_dir.mkdir(parents=True)
    if stamp_text is not None:
        text = root_side_manifest(SERVER_ROOT) if stamp_text == "release" else stamp_text
        (helper_dir / "root-side.sha256").write_text(text)

    result = subprocess.run(
        [
            "bash",
            "-c",
            f'set -euo pipefail; source "{_IMAGE_VALIDATION}"; '
            f'assert_root_side_stamp_matches_app "{tmp_path}"',
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == (0 if stamp_text == "release" else 1), result.stdout
    assert message in result.stdout
