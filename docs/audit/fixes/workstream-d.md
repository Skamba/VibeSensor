# Workstream D: sensors, settings, history/web seams, UI

Branch `worktree-agent-ac2248bffcdca7eff`, from `c0133a6`. Finding details are in
[`../reviews/`](../reviews/); the ranked list is in [`../README.md`](../README.md).

## Findings

### ARC-2 and MIN-4: fixed

A sensor's name and location had two owners and three stores, and the HTTP edge
picked 400 or 409 by matching message text.

- `SensorSettingsService` (`settings/sensor_settings.py`) is now the only owner of
  a sensor's assigned name and location. The ingest registry
  (`ingest/registry.py`) keeps only the name a sensor advertises. Its
  `set_location`/`set_name`/`clear_name` methods, its second
  `LocationAssignmentValidator` and the client-name persistence in
  `ingest/client_metadata.py` are gone. Offline sensors that have a stored
  location are listed from the settings.
- `HistoryDB` no longer reads or writes `client_names`. The table stays in the
  schema (`history/db_schema.py`) so existing databases open without a
  migration. `docs/history_db_schema.md` now calls it unused.
- `settings/location_assignment_validator.py` raises `UnknownLocationError` and
  `LocationConflictError`. `web/clients.py` maps them to 400 and 409, and no
  longer compares message text or writes to two stores.
- Tests updated across `tests/ingest/`, `tests/recording/`, `tests/settings/` and
  `tests/web/test_api_ws_health_and_clients.py`. `.github/instructions/backend.instructions.md`
  states the single owner.
- Commit `6fab048`.

### ARC-1: partly fixed

- Fixed: the settings snapshot has its own store,
  `settings/settings_store.py` (`SettingsSnapshotStore`), on HistoryDB's
  connections (`HistoryDB.settings_store()`). After that change and ARC-2,
  `settings` and `ingest` no longer name `HistoryDB`, even under
  `TYPE_CHECKING`. The `[tool.importlinter]` comment in
  `apps/server/pyproject.toml` lists the lower packages that still name a
  higher one through annotations. Commit `6fab048`.
- Skipped: `recording` (`recorder.py`, `persistence_writer.py`,
  `raw_capture_writer.py`, `status_reporting.py`) and `clock/run_times.py` still
  annotate `history.history_db.HistoryDB`. These packages write runs, so the fix
  is the reviewer's larger remedy: move the SQLite store below `settings`.
  That is effort L, and it would rewrite the HistoryDB open path, which
  fixer A owns in this round. The contracts themselves are unchanged.

### ARC-6: fixed

- `report/history_insights.py` (`build_history_insights`) now builds the History
  insights payload. It assembles the owner page, the checks, the
  current-car warning and the run-suitability warnings, which are worded and
  de-duplicated as on the PDF quality page. `web/history_services.py` only
  validates that payload against `HistoryInsightsResponse` and packages the
  export. `report` sits above `history` and below `web`, so no import-linter
  change was needed.
- Docs: `docs/report_pipeline.md` and `docs/ai/repo-map.md`. The
  `history/runs.py` docstring points to the new owner.
- Not done: `_is_electric_run` moved unchanged. Collapsing its copies elsewhere
  (`report/view_model.py`, `analysis/diagnosis.py`, the UI) belongs to
  ARC-9/fixer C.
- Commit `42c2006`.

### ARC-7: fixed

- `ReadinessCheckKey` and `ReadinessReason` are `Literal` aliases in
  `domain/capture_readiness.py`, used by the readiness dataclass and
  `web/models/recording.py`. The live rotational-speed `mode`/`reason` are
  Literals in `live/payload_types.py`.
- The generated contracts now carry unions. The UI's `KNOWN_REASONS`,
  `SPEED_REFERENCE_PROBLEMS`, `SPEED_SETUP_REASONS` and `MISSING_REFERENCES` are
  typed from them.
- UI tests that used codes the server never sends now use real ones.
- Commit `024bd37`.

### ARC-10: fixed

- `web/models/history.py` imports the owners' aliases instead of restating
  them: lifecycle stages, artifact availability, raw-capture finalize status,
  finalization stage status and loss severity.
- `recording/run_metadata.py` derives its status sets with `get_args`.
- Commit `a621efb`.

### ARC-14: fixed, except the `logging` config key

- `WebServices` fields in `web/router.py` are named after their classes, for
  example `sensor_settings` and `speed_source_settings` (commit `6fab048`).
- UI (commit `d9efae3`):
  - `api/settings.ts` keeps only `/api/settings` language, speed unit,
    analysis and cars. Speed source and OBD moved to `api/speed_source.ts`,
    update calls to `api/update.ts`, health and browser clock to
    `api/system.ts`, and ESP flash to `api/esp_flash.ts`.
  - `api/logging.ts` is now `api/recording.ts`, with `getRecordingStatus`,
    `startRecordingRun`, `stopRecordingRun` and `RecordingStatusPayload`.
  - Every API module imports `./types` once, by name, instead of twice as
    `Local` and `Transport`.
  - `docs/ai/repo-map.md` lists the modules.
- Skipped: the `logging` config section and the `dashboard.logging.*` i18n keys
  and DOM ids. The config key is deployed YAML and left to fixer A. The i18n
  keys and DOM ids are internal names that nothing misreads, and renaming
  them would only churn catalogues and smoke selectors.

### MIN-12: fixed

- Removed the dead CSS rules `.maintenance-log-anchor` and
  `.internet-panel__status`.
- Removed the unreachable `settings.update.phase.restore` and `.updating` labels
  (en, nl). Added `settings.update.phase.workflow` for the phase the update
  manager files unexpected errors under.
- `demo.ts` reads `EXPECTED_SCHEMA_VERSION` from the generated contract. The
  `EXPECTED_LIVE_PAYLOAD_SCHEMA_VERSION` alias is gone.
- The Sensors firmware notice uses one key, `settings.sensors.firmware.notice`,
  and `translate()` picks its `_one` form.
- Commit `09e09d4`.

### TST-6: fixed

- `apps/ui/biome.json` sets `suspicious.noFocusedTests` to `error`.
- `apps/ui/playwright.smoke.config.ts` sets `forbidOnly: !!process.env.CI`.
- Probes: a scratch spec with `test.only` made `npm run lint` exit 1, and
  `CI=1 npx playwright test --list` failed with "item focused with '.only' is
  not allowed". Both probe files were deleted.
- Documented in `apps/ui/README.md`.
- Commit `cc96942`.

## Validation

| Command | Result |
|---|---|
| `make lint` (Ruff, format, shellcheck, deptry, lint-imports, config preflight) | pass |
| `make typecheck-backend` | pass (412 files) |
| `pytest -q tests/history tests/web tests/report` | 973 passed |
| `make sync-contracts` | no diff |
| `make ui-typecheck` | pass |
| `make ui-test` / `npm run test:unit` | 282 passed (35 files) |
| `npm run lint`, `lint:unused`, `format:check` | pass |
| `cd apps/ui && npm run build` | pass |
| `npm run test:smoke` | see note: 73 of 74 passed |
| `make test` | 4,050 passed (14 min 25 s) |
| `make test-e2e` | 26 passed, 1 failed; the failure passed on a rerun (see note) |

Smoke note: the installed Playwright (1.64.1) expects browser builds that this
container lacks. The run used a scratch config, not committed, that pointed
`executablePath` at `/opt/pw-browsers/chromium` and turned off video, because
ffmpeg is missing too. Of 74 journeys, 73 passed. The one failure, "on a phone
... says why the run stopped", waits for the keep-awake video to play. It fails
the same way on the base commit `c0133a6` with this browser, so the cause is
the environment, not this branch.

E2E note: `test_recording_auto_stops_at_the_configured_cap_e2e` timed out
after 120 s waiting for post-analysis to finish. The machine's load average
was about 26 at the time, with several fixers running in parallel. Rerun
alone, it passed in 45 s.

## Merge notes

- Import-linter contracts are unchanged. Only the explanatory comment in
  `apps/server/pyproject.toml` changed.
- The generated contracts (`apps/ui/src/generated/http_api_contracts.ts`,
  `apps/ui/src/contracts/ws_payload_types.ts`) changed for ARC-7 and ARC-10.
  Re-run `make sync-contracts` after merging with other workstreams that
  touch API models.
- `WebServices` field renames affect `tests/test_support/web_state.py` and
  `app/composition.py`. The UI modules `api/logging.ts` and part of
  `api/settings.ts` moved, so other branches that import them need the new
  paths.
