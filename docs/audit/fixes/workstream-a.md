# Workstream A: runtime supervision, history DB start-up, updater

Branch `worktree-agent-a6f09456fa952cd61`, from `c0133a6`. Findings are from
[`../README.md`](../README.md) and [`../reviews/`](../reviews/). Each was
re-checked against the code before it was changed.

## Findings

| ID | Result | What changed |
|---|---|---|
| SRE-1 | Fixed | `app/background_tasks.py` restarts every supervised task after any exception or return (delay 1 s doubling to 60 s). Ingest, processing and persistence end the process (`app/process_exit.py`, status 1) after three restarts in a row, so systemd starts a fresh one. `docs/run_lifecycle.md`, `docs/operational-runbooks.md` ("The server restarted by itself"). Tests: `tests/app/test_background_tasks.py`, `test_lifecycle_manager_public_state.py`. |
| SRE-2 | Fixed | `history/db_quarantine.py`: a history DB that is not SQLite, malformed beyond opening, or of another schema version is moved (rename, with WAL files and `raw-runs/`) into `history-db-backups/` (newest two kept) and an empty DB is started. The per-start backup copy is gone. `/api/health` lists `history_db_quarantined` and degrades only the `database` subsystem, outside the overall status, so a boot check does not revert over it. `docs/history_db_schema.md`, runbook section. Tests: `tests/history/test_history_db_quarantine.py`, `tests/app/test_history_db_container_startup.py`. |
| SRE-3 (service watchdog) | Fixed, by an equivalent | `app/liveness_watchdog.py`: a thread ends the process (after dumping all stacks) when the event loop heartbeat or the processing loop's tick has not advanced for 120 s. Not `WatchdogSec` + `sd_notify`: an OTA update replaces only the wheel, both A/B slots run under the one unit, and a unit with `WatchdogSec` would kill any older release in the other slot that sends no keep-alive. The unit is unchanged. It cannot see a process stopped as a whole or stuck in native code holding the GIL; the Pi hardware watchdog (workstream B) covers a hung machine. Tests: `tests/app/test_liveness_watchdog.py`. |
| SRE-4 | Fixed | `updates/manager.py` logs any exception outside the updater's own types with its traceback and records the issue "Update failed with an unexpected error" (`status/tracker.py::fail_unexpected`), also when it comes from the clean-up of a cancelled job. `updates/transport/coordinator.py::prepare` rolls back after any exception or cancellation, not only `UpdateTransportError`. Tests: `tests/updates/test_update_manager_async.py`, `test_transport_coordinator.py`. |
| SRE-5 | Fixed | The boot-check deadline is 150 s (above the 90 s smoke timeout) plus 1 s per 10 MiB of history DB for the start-up `quick_check`, written into the pending marker by the installer (`updates/venv_install.py::boot_deadline_s`, `venv_slots.py`). The rate is an estimate for a slow SD card, not a measurement. `quick_check` stays on the start path. Tests: `tests/updates/test_venv_install.py`, `test_venv_slots.py`, `test_boot_check.py`. |
| SRE-6 | Fixed | Shutdown budgets are 3 + 3 + 10 s plus 2 s for worker threads, inside the unit's `TimeoutStopSec=20` (`app/lifecycle.py`); a test compares their sum with the unit file. The unit is unchanged because an update does not replace it. `docs/run_lifecycle.md`. Test: `tests/app/test_lifecycle_shutdown_consistency.py`. |
| SRE-8 | Fixed | `updates/asset_download.py` checks a stop flag before each chunk (`DownloadStoppedError`); `release_staging.py` sets it when the update is cancelled or times out and waits for the download thread (at most one read timeout) before removing the staging directory. The release check (`job.py::_find_latest_release`) still runs in an uncancellable thread; it makes a few small JSON requests, each bounded by its read timeout, and writes nothing. Tests: `tests/updates/test_release_staging.py`, `test_http_client.py`. |
| ARC-4 | Fixed | The verdict moved to `health/verdict.py::evaluate_health`, with `RuntimeHealthState` in `health/state.py`; `web/health_snapshot.py` only serialises it. Sensor timing reasons use `SensorTimingGuard`'s own list of degraded states. `.github/instructions/backend.instructions.md`, `.github/copilot-instructions.md`, `docs/ai/repo-map.md`. Tests: `tests/health/test_verdict.py`, `tests/web/test_system_health.py`. |
| MIN-7 | Fixed | Removed `vibesensor-fw-info` and `vibesensor-release-fetch` (`pyproject.toml`), `updates/releases/cli.py`, `cache_info_cli`, `FirmwareCache.info`, `FirmwareCacheInfoPayload`, the `__main__` block of `firmware_cache.py`, and their tests. `ServerReleaseFetcher.download_asset` now requires `dest_dir` (its only caller passes one). `vibesensor-fw-refresh` stays (installer, image build). |
| TST-9 | Fixed | `tests/app/test_lifecycle_startup.py` builds the runtime from `create_autospec` instances of each collaborator class, asserts which services start rather than their order, and passes `fail_on_process_exit` so a task that would end the process fails the test. Not `spec_set`: attributes the classes set in `__init__` (`raw_capture`, `state`, `job_task`) are not in their spec. `test_lifecycle_manager_public_state.py` already used autospec. Type-checking tests (`[tool.mypy] files`) is left to workstream E (pytest/mypy config). |
| TST-15 | Fixed | `filterwarnings` (`apps/server/pyproject.toml`) makes `ResourceWarning` and `pytest.PytestUnraisableExceptionWarning` errors. Leaks it exposed, found by running the suite with a `gc.collect()` after each test and by logging where each `sqlite3.connect` came from: (a) a production one, `HistoryDB.close()` left the raw-capture files of a run still recording open (`history/raw_capture_store.py::close`; test in `tests/history/test_interrupted_run_recovery.py`); (b) about 70 `HistoryDB`s dropped in reference cycles, now closed at teardown by an autouse fixture in `tests/conftest.py`; (c) `with sqlite3.connect(...)` (commits, does not close) in `tests/history/test_history_db_validation.py`; (d) the boot-check test HTTP server (`server_close`); (e) `make_logger` (`tests/recording/conftest.py`) now stops the post-analysis workers it started, which kept writing after the test. `.github/instructions/tests.instructions.md` states the rule. |

## Owner-approved breaking changes

| Item | Result | What changed |
|---|---|---|
| (1) Rename the `logging` config section | Done: now `storage` | `app/config_defaults.py`, `config_schema.py` (`StorageConfig`, `AppConfig.storage`), `config_loader.py`, `config.pi.yaml`, the smoke-test config builder (`updates/isolated_server_runtime.py`), `cli/preflight.py`, `docs/configuration_reference.md` (hand-written, no generator), runbook, READMEs, tests. A config with only `logging` is rejected at start-up with "config section 'logging' is now called 'storage'": warning and ignoring it like other retired keys would open a new, empty DB at the default path. A config with both reads `storage` and ignores `logging` with a warning, so one file works for an older release and this one. The update smoke test now also loads the device's own config with the candidate, so an update to a device whose `/etc/vibesensor/config.yaml` still says `logging` fails before it switches instead of being reverted by the boot check. No Pi image or install script writes the section itself; both copy `config.pi.yaml` only when no config exists. Tests: `tests/app/test_config.py`, `tests/updates/test_isolated_server_runtime.py`, `tests/updates/releases/test_release_validation.py`. |
| (2) Remove the whole-run sidecar clean-up | Done (verified) | `HistoryDB` no longer removes `whole-run-artifacts/` on open; its test and the "Retired whole-run data" section of `docs/history_db_schema.md` are gone. A leftover directory on an old device now stays. |
| (3) Remove the port-80 to 8000 fallback | Done | `app/serve.py::run_server` binds `server.port` only; `BACKUP_SERVER_PORT` and the retry are gone, and a bind error ends the process. `docs/configuration_reference.md`, `docs/operational-runbooks.md` (health checks use one port), `docs/user_journeys.md`, `infra/pi-image/pi-gen/README.md`. This also closes NEW-9 (workstream E's list). Tests: `tests/app/test_app_main.py`. |

## Merge notes

- `ROOT_SIDE_DIGEST`: unchanged. Nothing under `apps/server/systemd/`,
  `scripts/` or `root-helpers/` changed (SRE-3 and SRE-6 deliberately leave
  the unit alone).
- Contracts: `make sync-contracts` regenerated `apps/ui/src/generated/http_api_contracts.ts`
  for the new optional `history_db_quarantined` health field (in commit
  `03aa8e8`, with the UI validator and test fixtures).
- Config key: `logging` -> `storage`. Devices installed before this branch
  need a `storage` section added to `/etc/vibesensor/config.yaml` before
  they can update (runbook: "Renamed `logging` config section"). Other
  branches that add tests or configs with `"logging": {"history_db_path": ...}`
  must use `storage`.
- `run_server_with_port_fallback` is now `run_server`; `ServerReleaseFetcher.download_asset`
  takes a required `dest_dir` and an optional `stop`.

## Validation

Run in the worktree with the repo `.venv` (Python 3.13.5):

| Command | Result |
|---|---|
| `make lint` | passed |
| `make typecheck-backend` | passed (414 source files) |
| `make sync-contracts` | no change to the generated contracts |
| `make ui-typecheck` | passed |
| `pytest -n 8 -m "not diagnostic_matrix" apps/server/tests` (with the new `filterwarnings`) | 4111 passed |
| `make test` | 4111 passed (3 min 3 s) |
| `make test-e2e` | 27 passed |

Each behaviour change has a test written to fail without it; for TST-15 (a)
this was confirmed by running the test against the unchanged code, for the
others it follows from what the test asserts. Not run: Playwright smoke, `pio test`, the
diagnostic matrix, a Pi image build, and a real OTA update on a Pi (the
`logging` -> `storage` migration path is covered by unit and subprocess tests
only).
