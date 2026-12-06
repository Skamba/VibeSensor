# Server backend

FastAPI backend for VibeSensor. It ingests UDP telemetry from ESP32 sensor nodes, runs vibration analysis, serves the browser UI over HTTP and WebSocket, stores run history in SQLite, and generates PDF diagnostic reports.

## Source of truth

- Backend package: `apps/server/vibesensor/`
- Protocol and wire-level details: `docs/protocol.md`
- Test layout: `docs/testing.md`
- Repo map: `docs/ai/repo-map.md`; runbooks: `docs/operational-runbooks.md`

## Current architecture

```text
ESP32 nodes -> ingest/ -> live/ (+ dsp/) -> web/ (HTTP + /ws) -> apps/ui
                       -> recording/ -> history/ (SQLite)
completed run -> analysis/ -> summary/ -> history/ -> report/ (view_model.py -> pdf.py) -> web/
```

All paths above are under `apps/server/vibesensor/`; `app/` wires them together
and `settings/`, `speed/`, `updates/`, and `simulator/` sit beside them. See
[docs/ai/repo-map.md#backend-package-ownership](../../docs/ai/repo-map.md#backend-package-ownership)
for the per-package ownership map. This README stays focused on
backend-specific setup, configuration, routes, updates, and testing.

## Package rules

Backend code is organised as one package per feature; each package owns its
types, logic, and persistence glue. `domain/` holds the core value objects and
`common/` only small cross-cutting helpers. Import names from the module that
defines them (no package-level re-exports), annotate collaborators with their
concrete classes, and wire services with plain constructor calls in
`app/composition.py`.

`apps/server/pyproject.toml` (`[tool.importlinter]`) enforces one layer order,
top to bottom: `cli`/`simulator` > `app` > `web` > `analysis` > `report` >
`history` > `summary` > `health` > `recording` > `live` > `ingest`/`dsp` > `power`/
`settings`/`updates`/`hotspot` > `clock`/`speed` > `domain`/`common`. A
package imports only packages below it, so no package import cycle can return;
the contract's `ignore_imports` names the one known exception (recording
reusing analysis). Annotation-only (`TYPE_CHECKING`) imports
are exempt. When the contract fails, move the code to the package that owns it
instead of widening the import.

## State and configuration scopes

Several issue reports have described the backend as one pool of global mutable
state. Current `main` is intentionally split more narrowly:

- `AppConfig` in `vibesensor.app.config_schema` owns YAML-backed deployment
  configuration loaded at startup: hotspot identity, network bindings, GPS,
  data paths, and the recording cap.
- `BootstrapEnvSettings` and `UpdateEnvSettings` in
  `vibesensor.common.process_settings` own process-level env overrides and
  feature flags such as config-path selection, static-asset mounting, and
  updater/release path/repo defaults.
- Focused persisted settings services own user-facing runtime settings: car
  profiles and the active car's analysis settings (`CarSettingsService`),
  speed-source preferences (`SpeedSourceSettingsService`, which also pushes
  the saved selection into the live speed source), language/units
  (`UiPreferencesService`), and canonical sensor metadata
  (`SensorSettingsService`). A shared settings snapshot coordinator owns only
  the single stored snapshot's load/save/rollback mechanics.
  `build_settings_services()` in `vibesensor.settings.services` builds those
  focused services around one coordinator. Sensor location
  assignment also delegates through `SensorSettingsService`.
  Routes and runtime collaborators take the focused settings service they
  need rather than reaching into persistence internals; `web/sensors.py`
  remains the only HTTP surface allowed to delegate location writes through
  `assign_sensor_location()`.
- `vibesensor.app.composition.build_runtime()` is the composition root. It
  constructs every service with plain constructor calls and returns one
  `AppRuntime`: the `LifecycleRuntime` started/stopped by `LifecycleManager`
  plus the `WebServices` that `web.router.create_router()` turns into routes.
- Run lifecycle helpers (`RunLifecycleState`, `RunRecorder`,
  `PostAnalysisWorker`) own live per-process coordination and per-run state.
- History persistence is one synchronous repository, `HistoryDB`
  (`vibesensor/history/history_db.py`), over stdlib `sqlite3`; see
  [docs/history_db_schema.md](../../docs/history_db_schema.md). The live
  recording path and the post-analysis/report path remain separate phases with
  different owners even though they share one SQLite file.

That separation is deliberate: deployment config, mutable user settings, and
run-attached snapshots are related, but they are not interchangeable sources of
truth.

## Startup sequencing

Backend startup is explicit rather than ambient:

1. `vibesensor-server` (`vibesensor.app.serve`) starts Granian, whose worker
   process calls `vibesensor.app.bootstrap:create_app_from_env` to resolve config
   and build the runtime/container. The supervisor process itself never imports
   the app: Granian forks the worker, and whatever the supervisor had imported
   would stay resident there as a second copy (about 23 MB more private memory
   on the Pi).
2. `LifecycleManager.start()` runs lightweight startup validation, opens the UDP
   receiver, starts the control plane, and then launches the supervised
   processing, WebSocket, metrics, GPS, and update-recovery tasks in a declared
   order.
3. The runtime is only marked ready after those startup phases succeed.

See `apps/server/vibesensor/app/lifecycle.py` and
`apps/server/tests/app/test_lifecycle.py` for the executable phase
contract.

## Important directories

```text
apps/server/
├── pyproject.toml
├── Dockerfile
├── config.dev.yaml
├── config.docker.yaml
├── config.pi.yaml
├── data/            (created at runtime; gitignored)
├── root-helpers/
├── scripts/
├── systemd/
├── tests/
├── tests_e2e/
└── vibesensor/
```

- `data/`: runtime state, history database, and local logs for native/dev flows.
- `vibesensor/data/`: packaged static data such as report i18n JSON, canonical vehicle configurations, source-document metadata, and scripted scenarios.
- `vibesensor/static/`: built UI assets served by FastAPI.
- `scripts/` and `systemd/`: Pi deployment and hotspot support.
- `root-helpers/`: the stdlib-only scripts that run as root on the Pi.
- `tests/`: pytest suite, organized by backend ownership boundary.
- `tests_e2e/`: process-backed end-to-end suite (`make test-e2e`).

## Local development

Use the top-level [README quickstart](../../README.md#quick-start) for the
supported Docker and native bootstrap commands, then come back here for
backend-specific configuration and CLI details.

The local development configs default the HTTP listener to port `8000`.

For native backend iteration, run `vibesensor-server --reload --config
apps/server/config.dev.yaml` from the repo root so Python changes hot-reload
while the Vite dev server proxies browser traffic to `http://127.0.0.1:8000`.
Linux, Docker, and Raspberry Pi backend runs use Granian with the canonical
`uvloop` event loop; unsupported non-Linux local development falls back to
Granian on the default asyncio loop.

## Dependency management

Backend Python dependencies are declared in `apps/server/pyproject.toml` with
bounded version ranges. `apps/server/constraints.txt` pins the runtime
dependencies (and the `esp` extra) to exact versions that exist as Pi wheels
(CPython 3.13, armv7l, PyPI + piwheels). `make setup`, CI, the Docker image,
release smoke and the release's Pi wheelhouse all install with
`-c apps/server/constraints.txt`, so a release ships the versions the tests ran
against. Dev-only tools are not pinned.

- Refresh the pins with `make update-constraints` (needs network), then
  `make setup` and the usual gates. Do this after changing a runtime
  dependency range in `pyproject.toml`; a hygiene test fails when a pin falls
  outside its declared range.
- When a dev tool caps a runtime dependency (pytest-httpx supports one httpx
  series), give the runtime dependency the same cap so the Pi gets the tested
  version. `.github/dependabot.yml` ignores the httpx series pytest-httpx does
  not accept yet; lift that ignore when you raise the cap.
- `deptry . tests --config pyproject.toml` checks declared-import hygiene and
  CI runs `pip check`.

## Payload boundary pattern

Updater status persistence and `/api/update/status` now share one msgspec-owned
boundary in `vibesensor/updates/status/payload_codec.py`. Persisted
settings snapshots now follow the same pattern in
`vibesensor/settings/snapshot_codec.py`.

- Keep the domain models (`UpdateJobStatus`, `UpdateRuntimeDetails`,
  `UpdateIssue`) as the internal source of truth.
- Use `Update*Payload` `msgspec.Struct` types only at the persistence/HTTP
  boundary, then route both JSON file I/O and FastAPI response shaping through
  `update_status_to_payload()`, `update_status_to_builtins()`,
  `update_status_to_json()`, and `update_status_from_json()`.
- Keep compatibility code narrow: legacy persisted status oddities normalize in
  one decode fallback path instead of leaking loose coercion into domain models
  or route handlers.
- Use the same pattern for internal persisted settings/user-preference snapshots:
  msgspec structs own the SQLite codec boundary, legacy loose JSON is normalized
  in one fallback decode path, and higher-level settings services still expose
  stable builtins/HTTP payloads above that boundary.
- Keep Pydantic response models at the HTTP edge when OpenAPI generation still
  depends on them; msgspec feeds those models with already-validated builtins.

For repeatable codec comparisons, run the explicit benchmark suite:

```bash
make benchmark-backend BENCHMARK_OPTS="--benchmark-save=update-status-codec"
make benchmark-compare-backend
```

The default benchmark target list is defined in the repository `Makefile` and
includes the updater-status codec benchmark. Saved runs land in
`apps/server/.benchmarks/` so later runs can be compared with the same targets.

## Configuration

Configuration is YAML-based. Runtime defaults live in `vibesensor/app/config_defaults.py`, and `load_config()` applies precedence `DEFAULT_CONFIG -> selected YAML override file -> typed validation/clamping`. Run `vibesensor-config-preflight --dump-defaults` to see all available keys with defaults, or run `vibesensor-config-preflight apps/server/config.dev.yaml` / `apps/server/config.docker.yaml` to inspect a resolved override file.

Use [docs/configuration_reference.md](../../docs/configuration_reference.md) for
the key-by-key operator reference.

Those YAML files cover deployment/process settings. User-facing runtime
preferences are stored separately through the focused persisted settings
services over one settings snapshot in `history.db`; runtime consumers read the
derived current-context view rather than mutating persisted settings directly,
and completed runs persist immutable per-run snapshots for later
analysis/reporting. Persisted sensor display metadata also lives in that shared
settings snapshot, while `SensorRegistry` remains the owner of live
transport/connection state only.

For live sensor presence, `SensorRegistry` keeps reporting `connected: true` on
`/api/sensors` and `/ws` for 10 s after the last packet, and keeps stale sensors
and their metadata for 120 s before evicting them (see
`vibesensor/ingest/registry.py`).

Runs are kept however old. Startup deletes the oldest finished (`complete` /
`error`) runs only while the data disk has less than 1 GiB free
(`RUN_HISTORY_MIN_FREE_BYTES` in `vibesensor/app/composition.py`).

## Environment variables

Prefer YAML config for normal runtime settings. The backend resolves the
environment-driven startup/static layer through
`vibesensor.common.process_settings` so env names, defaults, and validation
stay in one typed owner instead of being spread across bootstrap and updater
modules.

Those process settings stay separate from the persisted user settings services:
car, analysis, speed-source, UI-preference, and sensor-metadata state still
live in the settings snapshot/history DB flow because they need transactional
mutation and per-run snapshot behavior that env/process settings do not.

The backend supports this focused set of env overrides for packaging, service,
and debug workflows:

- `VIBESENSOR_CONFIG_PATH`: alternate config path used by the app factory and
  the hotspot/systemd launch path.
- `VIBESENSOR_SERVE_STATIC=0`: disable mounting bundled UI static files for
  API-only runs, backend tests, or release validation helpers.

Importing `vibesensor.app`, `vibesensor.app.bootstrap` or `vibesensor.app.serve`
is side-effect free. Config loading, runtime construction, SQLite opening, and static-asset
validation happen only when callers explicitly invoke `create_app(...)` or the
CLI startup path.

Updater and release tooling also expose focused overrides:

- `VIBESENSOR_FIRMWARE_CACHE_DIR`
- `VIBESENSOR_FIRMWARE_REPO`
- `VIBESENSOR_FIRMWARE_CHANNEL`
- `VIBESENSOR_FIRMWARE_PINNED_TAG`
- `VIBESENSOR_SERVER_REPO`
- `VIBESENSOR_UPDATE_STATE_PATH`
- `VIBESENSOR_PRIVILEGED_SOCKET` (privileged helper socket; default
  `/run/vibesensor-privileged.sock`)

Those update-related variables are intended for controlled packaging, staging,
or recovery scenarios rather than day-to-day dashboard use.

The server writes its runtime files next to the history database
(the history DB path setting in
[docs/configuration_reference.md](../../docs/configuration_reference.md);
`apps/server/data/` with the dev and Docker configs, `/var/lib/vibesensor/` on
the Pi):

- `history.db` (plus `-wal`/`-shm`): run history and settings.
- `raw-runs/<run_id>/`: each run's raw accelerometer capture.
- `app.log`: the application log.
- `clock_state.json`, `power_state.json`: per-boot clock and power state.
- `history-db-backups/`: backup of a database the server could not open at start-up.

`apps/server/data/` is gitignored.

Bundled static data ships under `apps/server/vibesensor/data/`, including
`report_i18n.json`, `vehicle_configurations/**/*.json`, and the scripted scenario
resources.

## Pi deployment & service operations

Use the top-level [README deployment section](../../README.md#deploying-to-raspberry-pi)
to choose between manual install and the prebuilt image flow. After the software
is on the device, this README owns the backend-side service and config path.

- Runtime config lives at `/etc/vibesensor/config.yaml`. Manual install copies
  `apps/server/config.pi.yaml` there on first install, and the prebuilt image
  bakes the same overlay into the image build.
- Validate the on-device config before restarting services:

  ```bash
  /path/to/venv/bin/vibesensor-config-preflight /etc/vibesensor/config.yaml
  ```

- The main service units are:
  - `vibesensor.service`
  - `vibesensor-hotspot.service`
  - `vibesensor-hotspot-self-heal.timer` (hotspot watchdog: brings `VibeSensor-AP`
    back up, then re-provisions it via `vibesensor-hotspot.service`)
  - `vibesensor-privileged.socket` (root commands for the updater and Bluetooth
    OBD admin; `vibesensor.service` runs with `NoNewPrivileges=true` and never
    uses sudo; see
    [docs/operational-runbooks.md](../../docs/operational-runbooks.md#one-time-migration-to-the-privileged-helper))
- `scripts/install_systemd_units.sh` renders and enables all of these units and
  copies `root-helpers/` into root-owned `/usr/local/lib/vibesensor`, the only
  place root units run code from (system `/usr/bin/python3 -I`, never the venv).
  `install_pi.sh` runs it, and it doubles as the offline migration path. It
  also writes a manifest of the installed root side to
  `/usr/local/lib/vibesensor/root-side.sha256`. In-app updates replace only the
  venv, so `/api/health` (`root_side`) and the System Update page (Settings → Advanced) report when the
  installed root side differs from the release's. Prebuilt-image devices take a
  new root side with `scripts/push_root_side.sh pi@10.4.0.1`, run from a release
  checkout; see
  [Installing a release's root side](../../docs/operational-runbooks.md#installing-a-releases-root-side).

- Common service operations:

  ```bash
  sudo systemctl status vibesensor.service vibesensor-hotspot.service --no-pager
  sudo systemctl restart vibesensor.service
  sudo systemctl restart vibesensor-hotspot.service
  sudo systemctl status vibesensor-hotspot-self-heal.timer --no-pager
  sudo journalctl -u vibesensor.service -u vibesensor-hotspot.service -n 200 --no-pager
  ```

- Hotspot diagnostics are written under `/var/log/wifi/`, including
  `hotspot.log` plus the latest `summary.txt`/dump files emitted by
  `/usr/local/lib/vibesensor/hotspot_nmcli.sh` (source:
  `apps/server/root-helpers/hotspot_nmcli.sh`). The script also logs to the
  journal, keeps an AP profile that already matches the config, and backs off
  to one retry every 2 min while it keeps failing.
- Backend runtime data lives under `/var/lib/vibesensor/` and `/var/log/vibesensor/`
  on Pi installs.
- First verification after install/flash:

  ```bash
  curl -sf http://10.4.0.1/api/health || curl -sf http://10.4.0.1:8000/api/health
  curl -sf http://10.4.0.1/api/sensors || curl -sf http://10.4.0.1:8000/api/sensors
  ```

Use [docs/configuration_reference.md](../../docs/configuration_reference.md) for
config tuning, [docs/operational-runbooks.md](../../docs/operational-runbooks.md)
for incident response, and
[infra/pi-image/pi-gen/README.md](../../infra/pi-image/pi-gen/README.md) for the
image-build path and artifact validation.

## Observability

When `storage.app_log_path` is configured, the backend writes structured JSON
application logs instead of plain text. Each HTTP response now echoes an
`X-Request-ID` header, and matching request-scoped log entries carry the same
`request_id` field so operators can correlate a client-visible failure with the
server log line that handled it.

Successful settings writes also emit `settings_change` audit entries with
before/after values for the changed setting or car profile. That gives a stable
operator trail for configuration changes without adding a second persistence
path.

Run transitions now also emit structured `run_lifecycle` records with a
`run_action` (`started` or `stopped`), the `run_id`, timestamps, and, for stop
events, the stop reason plus written/dropped sample counters. That gives
operators a queryable trail for manual stops, restart rollovers, inactivity
auto-stops, and shutdown cleanup without stitching together multiple log
messages.

## HTTP and WebSocket surface

The API surface is implemented in `apps/server/vibesensor/web/`; `web/router.py` assembles every route group from `WebServices`.

Start here for the human-facing API overview, then use the generated contracts for endpoint-level detail:

- `make sync-contracts` regenerates the committed UI contract TypeScript (`apps/ui/src/generated/http_api_contracts.ts`, `apps/ui/src/contracts/ws_payload_types.ts`), `apps/ui/src/constants.ts`, and `docs/protocol.md` from backend sources. See `apps/ui/README.md` § "Contract sync".
- For the full OpenAPI document (request/response shapes, route descriptions, documented HTTP error responses), run `python -m vibesensor.cli.http_api_schema_export` or open `/docs` on a running server. `python -m vibesensor.cli.ws_schema_export` prints the WebSocket payload JSON Schema.
- Pair the generated WS types with `apps/ui/README.md` § "WebSocket contract boundary" for the human-readable field guide.
- `docs/operational-runbooks.md` covers `/api/health` interpretation and stale-live-update debugging steps.

Current route groups:

- `health.py` — `/api/health` runtime, startup, and degradation snapshots.
- `sensors.py` — sensor inventory, location assignment, and identify/blink actions.
- `settings/` — aggregated settings routes split across cars, speed source, OBD admin, UI preferences, and analysis micro-routers.
- `recording.py` — recording lifecycle control and status.
- `history.py` — saved runs, insights, reports, and exports.
- `websocket.py` — `/ws` live update stream and selected-sensor updates.
- `updates.py` — software updater and ESP flash workflows.
- `car_library.py` — bundled car library: brands and their models (each with its body type and variants).

### HTTP API schema export and versioning stance

- Refresh all committed contract artifacts with `make sync-contracts`; CI's
  `integration` job reruns it and fails on any diff.
- The current HTTP API intentionally remains a single unversioned `/api/*`
  surface because the backend and bundled UI ship atomically.
- If independent or third-party clients become a real compatibility concern,
  introduce explicit path versioning starting at `/api/v1/` rather than adding
  ad hoc compatibility shims to the current routes.

### Common error semantics

The exported OpenAPI schema documents per-route error responses. The main status
families currently used across the HTTP adapters are:

- `400` — invalid identifiers, malformed request values, or invalid config-style inputs.
- `404` — unknown sensors, runs, or car-library entities.
- `409` — state conflicts such as already-running workflows or location collisions.
- `422` — history/analysis requests that are structurally valid but not currently available for the run state.
- `503` — live sensor actions that cannot be served because the device is not currently reachable.
- `500` — unexpected internal failures that escape the route-specific error mapping.

WebSocket error frames are separate from `LiveWsPayload` and currently use
`{"error": "payload_build_failed"}` when the server cannot assemble a live
update tick.

## Reports

Render the PDF report of a run stored in a history database:

```bash
vibesensor-report path/to/history.db <run_id> --lang en --output report.pdf
```

`report/view_model.py` turns the stored analysis (its `diagnosis` block) and the
run metadata into every string the PDF shows; `report/pdf.py` draws one page per
function with ReportLab. See `docs/report_pipeline.md`.

## Updates

Production devices use the wheel-based updater in
`apps/server/vibesensor/updates/`, with `manager.py` as the public
API and `job.py` holding the linear update flow (validate, prepare transport,
check release, stage, install into a new venv slot, switch, restart, clean up).

The server venv uses A/B slots: `apps/server/.venv/current` points at
`.venv/slots/<version>`, and `.venv/bin`, `.venv/lib`, and `.venv/pyvenv.cfg`
are symlinks through `current`, so systemd units keep using
`.venv/bin/vibesensor-server`. An update installs the release into a new slot,
smoke-tests it in an isolated server, flips `current`, and restarts. A new slot is a
fresh venv. Its dependencies come from the release's Pi wheelhouse asset
(`vibesensor-wheelhouse-<version>-cp313-linux_armv7l.tar`, built by
`tools/release/main_release.py build-wheelhouse`) and are installed offline with
`pip --no-index`, so releases can change dependencies without a reflash. The new
slot's `bin/vibesensor-server` is the boot-check launcher
(`updates/boot_check.py`): if the new version keeps crashing or does not work
within 60 s (startup, startup tasks, database, or processing loop failing;
sensor and device warnings do not count), it flips `current` back and the
previous version starts again.
The previous slot is kept until the next update.

Firmware update code lives under
`apps/server/vibesensor/updates/firmware/`:
`firmware_cache.py` is the thin public cache/CLI surface,
`firmware_release_fetcher.py` owns GitHub firmware HTTP access,
`firmware_bundle.py` owns bundle extraction/validation/metadata helpers,
`firmware_types.py` owns updater-local cache/release contracts, and
`esp_flash_manager.py` owns ESP flashing orchestration (erase, then write the
bundle plus `sensor_wifi_nvs.py`'s NVS image carrying the current `ap.ssid` /
`ap.psk`, so flashed sensors join this hotspot). An update and a flash never
overlap: each manager's `start` refuses with a conflict while the other runs,
and a flash also waits out the restart a successful update schedules.
Wi-Fi/uplink recovery
code lives under `apps/server/vibesensor/updates/wifi/` and
`apps/server/vibesensor/updates/transport/`.

- The updater's retry and polling loops are plain fixed-interval loops owned
  by each step: `wifi/wifi_uplink_setup.py` retries SSID scan lag,
  `wifi/wifi_hotspot_recovery.py` retries hotspot restore,
  `transport/uplink_readiness.py` polls DNS readiness, and
  `releases/release_validation.py` polls packaged smoke-server startup.
  Backend restart scheduling in `job.py` is a two-command fallback path, not a
  timed retry policy.

- Normal delivery should go through release wheels.
- Do not rely on manual edits inside deployed `site-packages` as a normal workflow.
- Emergency in-place patching is allowed only to restore a broken live updater and must be followed by the matching in-repo fix, validation, and a successful updater run.

## Testing

Use [docs/testing.md](../../docs/testing.md) for backend validation commands,
the full test map, and command selection guidance.

`make typecheck-backend` is the enforced backend static-typing gate for the `vibesensor` package. It checks backend files by default without an internal module denylist. Use `docs/testing.md` for the full test map. Start with the matching mirrored feature directory under `apps/server/tests/`, then add `integration/` coverage when the behavior crosses package boundaries.

When tightening Python types, treat `Any` as a smell rather than a shortcut: prefer shared `JsonValue`/`JsonObject` aliases for persisted JSON, `TypedDict`/dataclass contracts for nested payloads, and `ParamSpec` for generic callable wrappers so mypy reflects the real runtime contract instead of a permissive fallback.
