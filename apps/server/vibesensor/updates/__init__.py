"""Updater subsystem package.

- ``manager.py`` owns the public updater API: start, cancel, task supervision,
  timeout/cancellation reporting, and startup recovery entry.
- ``job.py`` owns one update run as a linear async flow (validate, prepare
  transport, check release, refresh firmware or stage and install into a new
  venv slot, complete, switch, restart, clean up) plus recovery of
  interrupted runs and reporting of boot-check reverts.
- ``runtime.py`` composes the manager, job, and their collaborators.
- ``venv_slots.py`` owns the A/B venv layout under ``.venv`` (adoption of a
  plain venv, activate, prune); ``venv_install.py`` installs a release and its
  wheelhouse into a fresh slot and smoke-tests it; ``boot_check.py`` is the stdlib-only
  launcher that confirms or reverts a new slot after the restart.
- ``release_staging.py`` owns release wheel + wheelhouse download, SHA-256
  verification, and safe wheelhouse extraction.
- ``artifact_validation.py`` owns wheel artifact and metadata validation.
- ``validation.py`` owns pre-flight prerequisite checks.
- ``runner.py`` owns command execution primitives (``CommandRunner``,
  ``UpdateCommandExecutor``, which logs each command to the status tracker).
  ``privileged=True`` commands go to the root-side privileged helper
  (``vibesensor.common.privileged_helper``), never through sudo.
- ``wifi/`` is the Wi-Fi transport: ``wifi_session.py`` hands the radio from the
  hotspot to an uplink and back; ``usb_internet.py`` is the USB transport over
  an uplink that is already there, found by ``usb_status.py``. Both wait for DNS
  through ``uplink_readiness.py``.
- ``firmware/`` owns ESP firmware cache refresh and flashing.
- ``status/`` owns the status tracker (phase rules, log/issues, secret redaction,
  terminal outcomes) plus the persisted/HTTP payload codec and state store.
"""
