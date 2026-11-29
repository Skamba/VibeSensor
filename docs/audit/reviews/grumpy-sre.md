# VibeSensor technical-debt review: the Grumpy SRE

## Verdict

The hard parts are better than I expected: the A/B slot flip is atomic and fsynced, raw capture checkpoints and recovers, subprocesses have timeouts, and almost nobody swallows exceptions. The debt is in the other direction. Handlers are so narrow that one unexpected exception parks a core task forever, the process stays "active (running)" in systemd, and nothing restarts it. There is no liveness watchdog at any layer on the Pi, and the firmware watchdog does not cover the task that does the sampling. The rollback story covers code but not data: a history DB the running version cannot open is a restart loop that copies the DB to the SD card on every lap. Fix findings 1 to 4 before the next release that touches the schema.

Scope: I read the code cited below. I ran no tests (the backend's dependencies are not installed in this container); the only thing I executed was a stdlib `sqlite3` check for finding 2. Where a consequence is inferred and not observed, it says so.

---

## Findings (ranked)

### 1. A background task that hits one unexpected exception is dead until the next power cycle
- Severity: high
- Effort to fix: M
- Area: backend
- Evidence:
  - `apps/server/vibesensor/app/background_tasks.py:125-131`: any non-restartable `Exception` goes to `_record_terminal_failure` and the supervisor `return`s. A task that returns normally is treated the same way.
  - `apps/server/vibesensor/app/lifecycle.py:199-240` and `:254`: only `ws-broadcast` passes `restartable_exceptions`. `udp-data-consumer`, `processing-loop`, `metrics-log`, `gps-speed`, `obd-speed`, `clock-watch` and `power-watch` get none.
  - `apps/server/vibesensor/ingest/udp_data_rx.py:121-138`: `process_queue` catches only `DatagramDispatchError`.
  - `apps/server/vibesensor/live/processing_loop.py:50` and `:478`: only `OSError`/`ProcessingError` become a retried `ProcessingTickFailure`; after three fatal cycles the loop raises on purpose (`:502`).
  - `apps/server/vibesensor/recording/recorder.py:576-611`: `_run_tick` catches only `TimeoutError`.
  - `docs/run_lifecycle.md:323-325` says `TaskSupervisor` "owns restart/backoff for long-lived runtime services such as `processing-loop`, `ws-broadcast`, `gps-speed`, `obd-speed`, and the UDP data consumer". The code restarts one of those five.
- Why it is debt: one `ValueError`, `KeyError` or `IndexError` from one odd datagram or one bad FFT input kills ingest, processing or sample persistence for the rest of the drive. The process keeps running, so `Restart=on-failure` never fires. The only signal is `background_task_failures` in `/api/health`; the UI reads that field only in the update flow's validators (`apps/ui/src/api/update_validators.ts`). With the UDP consumer dead, the queue fills to 1024 and every later datagram is dropped with a rate-limited warning. Also a doc/code mismatch.
- Suggested remedy: decide per task whether a terminal failure should restart the task with backoff or exit the process non-zero so systemd restarts it; for ingest and processing, exiting is the honest choice. Then make the doc say what the code does.

### 2. A history DB the running version cannot open is a restart loop, and the "incompatible" path copies the DB every lap
- Severity: high
- Effort to fix: M
- Area: backend
- Evidence:
  - `apps/server/vibesensor/history/history_db.py:148-150` and `:162-176`: `_connect` runs `PRAGMA journal_mode=WAL` with no handler; `_open` re-raises anything. `apps/server/vibesensor/app/composition.py:92` constructs `HistoryDB` with no `try`. Only the soft case (`quick_check` returns rows) degrades to read-only.
  - Checked with stdlib `sqlite3` on an 8 KiB file of random bytes: `PRAGMA journal_mode=WAL` raises `DatabaseError: file is not a database`.
  - `apps/server/vibesensor/history/db_schema.py:155-172`: any `user_version` other than the current one (older or newer, there is no migration) raises `RuntimeError` after `_protect_incompatible_database` (`:209-235`) writes a full `sqlite3` backup named with a per-second timestamp (`:215-219`).
  - `apps/server/systemd/vibesensor.service:38-39`: `Restart=on-failure`, `RestartSec=2`.
  - `apps/server/vibesensor/updates/isolated_server_runtime.py:113`: the pre-install smoke test runs on a fresh, empty DB.
- Why it is debt: (a) a header-level corruption after a power cut on a cheap SD card means no UI at all, forever, and the fix needs SSH. (b) The A/B rollback reverts code, not data. Today any release that bumps `SCHEMA_VERSION` passes its smoke test, then fails both real starts on the device (two full DB copies) and is reverted. If a future release migrates in place and is then reverted for any other reason, the previous slot sees `newer-schema` on every start and, inferred from the unit's restart policy, writes another full copy roughly every 12 seconds until the disk is full. Nothing bounds or dedupes the backups.
- Suggested remedy: on an unopenable or incompatible DB, move it aside once (single well-known name, skip if a backup already exists) and start with a fresh DB plus a loud health flag. Give the updater a schema check before it activates a slot.

### 3. Nothing watches for a hung server or a hung Pi
- Severity: high
- Effort to fix: S
- Area: infra
- Evidence:
  - `apps/server/systemd/vibesensor.service:15-40`: `Type=simple`, no `WatchdogSec`. A search of the repo for `WatchdogSec`, `sd_notify`, `RuntimeWatchdogSec` and `dtparam=watchdog` finds nothing in `apps/server/systemd/`, `apps/server/scripts/` or `infra/pi-image/`.
  - `apps/server/vibesensor/app/serve.py:61-72`: Granian supervisor plus one worker; the supervisor does not check that the worker's event loop is turning.
  - The only watchdog on the Pi is for the hotspot (`apps/server/systemd/vibesensor-hotspot-self-heal.timer`).
- Why it is debt: a blocked event loop, a deadlock between the recorder's locks, or a kernel wedged by undervoltage leaves a box that is powered, on the hotspot, and useless. The user's only tool is the ignition key. Together with finding 1 this means every failure short of process exit is permanent for the drive.
- Suggested remedy: enable the Pi hardware watchdog through systemd (`RuntimeWatchdogSec`) in the image, and add `WatchdogSec` with a ping driven by the processing loop's tick, or a timer unit that restarts the service when `/api/health` stops answering.

### 4. The updater handles only its own exception family; anything else is a silent "failed" and can skip the hotspot rollback
- Severity: medium
- Effort to fix: S
- Area: backend
- Evidence:
  - `apps/server/vibesensor/updates/manager.py:76-115`: `_run_managed_workflow` catches `UpdateCleanupError`, `UpdateError`, `TimeoutError` and `CancelledError`. Any other exception reaches only `finally`, where `finish_cleanup` turns `running` into `failed` (`apps/server/vibesensor/updates/status/tracker.py:211-220`) without adding an issue or a log line. The task stays referenced in `self._task` (`manager.py:62`), so asyncio's "exception was never retrieved" message does not appear until the next update replaces it. No `add_done_callback` exists in `updates/`.
  - `apps/server/vibesensor/updates/transport/coordinator.py:35-44`: `prepare` rolls back only on `UpdateTransportError`.
  - `apps/server/vibesensor/updates/wifi/wifi_session.py:105-117` stops the hotspot first; `apps/server/vibesensor/updates/wifi/wifi_uplink_setup.py:70` then does `os.open("/dev/shm", O_TMPFILE …)`, which raises a plain `OSError` on failure.
  - `apps/server/vibesensor/updates/job.py:141` calls `_finalize(prepared_transport=None)`, and `coordinator.py:50-51` returns at once for `None`.
  - Other non-`UpdateError` raisers on the path: `UpdatePhaseTransitionError(ValueError)` (`tracker.py:85-150`), `RuntimeError` in `venv_slots.py:149`.
- Why it is debt: the user sees an update that failed with an empty issue list, the journal has nothing, and in the prepare case the hotspot stays down until the 2-minute watchdog timer notices (inferred from the watchdog logic in `apps/server/root-helpers/vibesensor_hotspot.py:171-197`). Debugging this from a phone that just lost its Wi-Fi is not possible.
- Suggested remedy: add a final `except Exception` in `_run_managed_workflow` that logs with traceback and records an issue, and make `coordinator.prepare` roll back on any exception.

### 5. Boot-check deadline is shorter than the smoke-test deadline, and real startup time grows with history size
- Severity: medium
- Effort to fix: S
- Area: backend
- Evidence:
  - `apps/server/vibesensor/updates/venv_install.py:29`: `SMOKE_TIMEOUT_S = 90.0`. `apps/server/vibesensor/updates/boot_check.py:41`: `HEALTH_DEADLINE_S = 60.0`, measured from before `execv` (`boot_check.py:212-235`), so it includes interpreter and import time.
  - `apps/server/vibesensor/history/history_db.py:168` runs `PRAGMA quick_check` over the whole file on every start, before the app can answer `/api/health`. `docs/operational-runbooks.md` ("Runs are kept however old") says history is pruned only below 1 GiB free.
  - The smoke test uses an empty DB (`isolated_server_runtime.py:113`).
- Why it is debt: a candidate that needed 70 s in the smoke test is accepted, then reverted at 60 s after the real restart. Separately, and this is an inference I did not measure, `quick_check` on a multi-hundred-megabyte DB on an SD card can by itself push a healthy candidate past 60 s, so the devices with the most data would be the ones that can never update. The revert is safe, but the user gets "did not start healthy" for a release that is fine.
- Suggested remedy: make the boot deadline at least the smoke timeout plus margin, and either move `quick_check` off the startup path or report "starting, checking database" as a state the boot check waits through.

### 6. Shutdown can take 55 s by its own budgets; systemd kills at 20 s
- Severity: medium
- Effort to fix: S
- Area: backend
- Evidence:
  - `apps/server/vibesensor/app/lifecycle.py:95-96`: 15 s for background cancel, 10 s for managed jobs. `:89` and `:319-336`: up to 30 s waiting for post-analysis. Nothing in `app/composition.py` overrides the 30 s.
  - `apps/server/vibesensor/recording/recorder.py:472-482`: the active recording is stopped inside that last phase, then the code waits for the analysis of the run it just stopped.
  - `apps/server/systemd/vibesensor.service:36-37`: `KillSignal=SIGINT`, `TimeoutStopSec=20`.
  - `apps/server/vibesensor/updates/job.py:209-232`: the updater restarts the service through `systemctl restart`.
- Why it is debt: a restart while a run is recording or being analysed is SIGKILLed mid-drain whenever the analysis needs more than about 20 s. The "Post-analysis did not finish within 30.0s" warning (`lifecycle.py:326`) cannot be logged for anything between 20 and 30 s, and the DB is not closed. Startup recovery picks the run up again, so this is lost time and a misleading log, not lost data; still, the two numbers contradict each other.
- Suggested remedy: set `TimeoutStopSec` above the sum of the in-process budgets, or cut the analysis drain to fit and stop the recording first.

### 7. Firmware: the sampling task has no watchdog and two failures stop sampling for good
- Severity: medium
- Effort to fix: S
- Area: firmware
- Evidence:
  - `firmware/esp/src/main.cpp:57-81`: the task watchdog is reconfigured and `enableLoopWDT()` enrols the Arduino loop only. `firmware/esp/src/runtime_sampling.cpp` has no `esp_task_wdt_add`.
  - `firmware/esp/src/runtime_sampling.cpp:322-325`: when `esp_timer_start_once` fails, the code prints a warning. `:331`: the task then blocks in `ulTaskNotifyTake(pdTRUE, portMAX_DELAY)`; no later poll is armed.
  - `firmware/esp/src/main.cpp:115-117`: `begin_sampling` failure prints a warning and the sensor keeps running.
  - `firmware/esp/HARDENING.md` describes the loop watchdog as "runtime watchdog".
- Why it is debt: in each case the loop task still sends HELLO, so the sensor looks connected while producing no data, and only unplugging it helps. The serial warning is invisible once the sensor is mounted in a wheel arch. The I2C recovery path itself is thorough; the gap is a task that is alive but not sampling.
- Suggested remedy: have the loop reboot (`esp_restart`) when the sampling snapshot shows no new reads for a few seconds, and restart on `begin_sampling` failure after a short delay.

### 8. A cancelled or timed-out update leaves its download thread running
- Severity: low
- Effort to fix: M
- Area: backend
- Evidence:
  - `apps/server/vibesensor/updates/release_staging.py:142-147` and `apps/server/vibesensor/updates/job.py:145` run downloads and the release check in `asyncio.to_thread`, which cannot be cancelled.
  - `apps/server/vibesensor/updates/http_client.py:108-112`: `timeout_s` is httpx's per-operation timeout, not a total. `apps/server/vibesensor/updates/asset_download.py:43-47` has a size cap but no deadline.
  - `apps/server/vibesensor/updates/manager.py:95-104` cancels the task and reports the timeout; `release_staging.py:113` then removes the staging directory the thread is still writing into.
- Why it is debt: a trickling connection is bounded only by the 900 s job timeout, and after that the thread keeps going until the socket errors. The `rmtree` can fail with "directory not empty" (reported as a cleanup failure) or the thread can recreate files after it. A new update can start while the old thread is alive. The next run's stale-staging sweep hides most of this.
- Suggested remedy: pass a deadline or a cancel flag into `download_release_asset` and check it per chunk.

### 9. The image build ships without baseline sensor firmware and only prints a warning
- Severity: low
- Effort to fix: S
- Area: infra
- Evidence:
  - `infra/pi-image/pi-gen/templates/stage-vibesensor/00-vibesensor/00-run.sh.template:174-175`: the firmware refresh ends in `|| true`; `:192-194` prints a warning when there is no baseline.
  - `infra/pi-image/pi-gen/lib/image_validation.sh:588-596`: validation also only warns.
- Why it is debt: a GitHub hiccup during the build produces an image that validates and cannot flash a sensor until the Pi has been online once. The first place anyone notices is in the car.
- Suggested remedy: fail the build (or validation) when the baseline is missing, with an explicit opt-out flag for offline builds.

### 10. Hotspot provisioning needs a writable `/var/log` before it does anything, and rewrites the profile on every boot
- Severity: low
- Effort to fix: S
- Area: infra
- Evidence:
  - `apps/server/root-helpers/hotspot_nmcli.sh:21-36`: `install -d`, `touch` and log rotation run under `set -Eeuo pipefail` before the `ERR` trap is installed at `:128`.
  - `:221-222`: the AP profile is deleted and re-added on every run. `:80-92`: eleven diagnostic files are written per phase, at least twice per run.
  - `apps/server/systemd/vibesensor-hotspot.service:15-16`: `Restart=on-failure`, `RestartSec=5`, no start limit set.
- Why it is debt: with a full or read-only root filesystem the script exits before it can log why, and systemd retries every five seconds indefinitely. NetworkManager's own autoconnect will normally still raise the existing profile (inference), so this is degraded repair, not a dead hotspot. Each boot also costs a profile rewrite and about two dozen small file writes on the SD card.
- Suggested remedy: make logging best-effort (fall back to the journal), install the trap first, and skip the delete/re-add when the stored profile already matches.

### 11. Root-side install swaps the helper directory with two renames
- Severity: low
- Effort to fix: S
- Area: infra
- Evidence: `apps/server/scripts/install_systemd_units.sh:56-61`: `mv DIR DIR.old` then `mv DIR.new DIR`. The comment at `:44-45` says a running helper "never sees a half-installed directory".
- Why it is debt: between the two renames `/usr/local/lib/vibesensor` does not exist. A power cut there leaves no hotspot script and no privileged helper at next boot, with a stale `.new` beside it that nothing picks up. The window is milliseconds and only during a manual install, so this is low, but the comment claims more than the code delivers.
- Suggested remedy: install into a versioned directory and flip a symlink with `rename`, as the venv slots already do.

---

## Things I checked and found fine

- **A/B slot switch and boot check** (`updates/venv_slots.py`, `updates/boot_check.py`): pending marker and symlink flip are written with temp file, fsync and directory fsync; the live slot is never modified; a crashing candidate is reverted on its third start; a missing previous slot is handled. `updates/validation.py:75-81` refuses a new update while a boot check is pending, which closes the prune-the-fallback race I went looking for.
- **Release download integrity** (`updates/release_staging.py`): SHA-256 required and verified, HTTPS enforced, size cap, tar members restricted to flat `.whl` files, staging on the SD card and swept on the next run.
- **Subprocess handling** (`updates/runner.py`): every command has a timeout, output capture is bounded to 64 KiB, the child is killed on timeout and on cancellation.
- **Privileged helper** (`root-helpers/vibesensor_privileged_helper.py`, `vibesensor_update_allowlist.sh`, `common/privileged_helper.py`, the socket units): request size, timeout and output are bounded on both sides, `RuntimeMaxSec=660` backstops the helper, the allowlist matches exact argument shapes.
- **Update status persistence** (`updates/status/payload_codec.py`): atomic write with fsync, tolerant load, log tail capped at 200 lines.
- **Interrupted-update recovery** (`updates/job.py:273-293`): a run cut off by restart is marked and the hotspot restored; the uplink profile is created with `autoconnect no`.
- **Raw capture and recorder persistence** (`recording/raw_capture_writer.py`, `recording/persistence_writer.py`): bounded queue with counted drops, write errors caught, counted and logged per chunk, periodic fsynced checkpoints, recovery of cut-off runs at startup.
- **UDP ingest queue** (`ingest/udp_data_rx.py`): bounded at 1024 with rate-limited drop logging and per-client drop counters.
- **Logging volume**: app log is a 5 MB rotating file with 3 backups; journald drop-in caps the persistent journal at 32 MB; hotspot log rotates at 5 MB.
- **Browser clock stepping** (`clock/browser_clock.py`): one step per boot, never during a recording, never when NTP is synchronised, state keyed on boot id.
- **Firmware Wi-Fi and transport** (`runtime_wifi.cpp`, `runtime_transport.cpp`, `runtime_queue.cpp`, `reliability.h`): reconnect backoff with jitter and cap, wrap-safe `millis()` arithmetic, non-blocking scan, bounded ACK drain, frame queue overwrites oldest with a counted drop, stale and over-retried frames dropped, compile-time clamps keep datagrams under MTU.
- **Broad exception handlers**: I grepped the backend for `except Exception`, `except BaseException` and `contextlib.suppress`; every hit either re-raises, records the failure, or guards a best-effort cleanup.

Not covered: `root-helpers/vibesensor_obd_admin.py`, the OBD and GPS services' internals, `updates/firmware/esp_flash_manager.py`, the USB-internet transport, the UI, and `infra/pi-image/pi-gen/lib/*.sh` beyond the two places cited.
