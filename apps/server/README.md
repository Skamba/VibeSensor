# Server backend

A FastAPI server that takes UDP data from the ESP32 sensors, shows it live over HTTP
and WebSocket, records runs in SQLite, diagnoses them after Stop and makes the PDF
report.

```text
sensors -> ingest/ -> live/ (+ dsp/) -> web/ (HTTP, /ws) -> apps/ui
                   -> recording/ -> history/ (SQLite)
finished run -> analysis/ -> summary/ -> history/ -> report/ -> web/
```

These packages are in `vibesensor/`. `app/composition.py` builds and wires every
service in one place.

| For | See |
|---|---|
| How each part works | [docs/README.md](../../docs/README.md) |
| Which package owns what | [repo-map.md](../../docs/ai/repo-map.md) |
| Package layers and coding rules | [copilot-instructions.md](../../.github/copilot-instructions.md) |
| Setup and first start | [README quick start](../../README.md#quick-start) |
| Tests and checks | [testing.md](../../docs/testing.md) |
| Config keys | [configuration_reference.md](../../docs/configuration_reference.md) |
| A misbehaving device | [operational-runbooks.md](../../docs/operational-runbooks.md) |

## Develop

```bash
vibesensor-server --reload --config apps/server/config.dev.yaml   # from the repo root, port 8000
```

Python changes reload the server; the Vite dev server passes the browser's requests on to
it. On Linux the server uses uvloop and does not start without it; elsewhere it uses the
standard asyncio loop.

**Keep the supervisor small.** Granian starts a worker process that imports the app
(`vibesensor.app.bootstrap:create_app_from_env`). The supervisor process
(`vibesensor.app.serve`) must never import it: Granian forks the worker, so whatever the
supervisor had imported stays in memory a second time, about 23 MB on the Pi.

Importing any app module has no side effects. Config, database and services open only when
the app is created. The server reports ready only after every startup step succeeded.

## Settings live in three places

| What | Where | Why there |
|---|---|---|
| Deployment: hotspot, ports, paths | The YAML config, read at startup | The operator owns it |
| What the user sets: cars, speed source, sensor names and places, language, units | `history.db`, saved before a change takes effect | It changes while running |
| What a run was recorded with | A snapshot with the run | A later change must not alter an old result |

## Dependencies

`pyproject.toml` declares version ranges. `constraints.txt` pins the runtime dependencies and
the `esp` extra to exact versions that exist as wheels for the Pi (CPython 3.13, armv7l, from
PyPI or piwheels). Setup, CI, Docker and the release all install with it, so a release ships the
versions the tests ran against. Development tools are not pinned.

- After changing a range: `make update-constraints` (needs network), `make setup`, and the usual
  checks. A test fails when a pin falls outside its range.
- When a development tool caps a runtime dependency, give the runtime dependency the same cap, so
  the Pi gets the tested version. That is why `httpx` is capped at what `pytest-httpx` supports.
  `.github/dependabot.yml` ignores the newer series; lift that when you raise the cap.

## Environment variables

Use the YAML config for normal settings. These are for packaging, recovery and tests:

| Variable | Meaning |
|---|---|
| `VIBESENSOR_CONFIG_PATH` | Config file to use |
| `VIBESENSOR_SERVE_STATIC=0` | Do not serve the built UI |
| `VIBESENSOR_SERVER_REPO`, `VIBESENSOR_FIRMWARE_REPO` | GitHub repositories (`owner/name`) that releases come from |
| `VIBESENSOR_FIRMWARE_CHANNEL` | `stable` (default) or `prerelease` |
| `VIBESENSOR_FIRMWARE_PINNED_TAG` | Use this firmware release only |
| `VIBESENSOR_FIRMWARE_CACHE_DIR` | Default `/var/lib/vibesensor/firmware` |
| `VIBESENSOR_REPO_PATH` | The installation; default `/opt/VibeSensor` |
| `VIBESENSOR_UPDATE_STATE_PATH` | Default `/var/lib/vibesensor/update/update_status.json` |
| `VIBESENSOR_PRIVILEGED_SOCKET` | Socket of the root helper; default `/run/vibesensor-privileged.sock` |
| `GITHUB_TOKEN` | Token for GitHub requests, optional |

## Files it writes

Next to the history database: `apps/server/data/` in development (gitignored),
`/var/lib/vibesensor/` on the Pi.

| File | Holds |
|---|---|
| `history.db` (`-wal`, `-shm`) | Runs and settings ([history_db_schema.md](../../docs/history_db_schema.md)) |
| `raw-runs/<run_id>/` | Raw samples of a run |
| `app.log` | JSON application log |
| `clock_state.json`, `power_state.json` | What this boot knows about its clock and power |
| `history-db-backups/` | Databases the server could not open and set aside |

## On the Pi

[Deploying to a Pi](../../README.md#deploying-to-raspberry-pi) covers installing. The config is
`/etc/vibesensor/config.yaml`, first copied from `config.pi.yaml`. Check it before a restart with
`vibesensor-config-preflight /etc/vibesensor/config.yaml`.

| Unit | Does |
|---|---|
| `vibesensor.service` | The server. It runs without root and cannot gain it (`NoNewPrivileges`) |
| `vibesensor-privileged.socket` | Runs the few commands that need root, for updates and OBD Bluetooth |
| `vibesensor-hotspot.service` | Sets up the hotspot |
| `vibesensor-hotspot-self-heal.timer` | Brings the hotspot back when it drops |

**Root runs only root-owned code.** `scripts/install_systemd_units.sh` installs the units and copies
`root-helpers/` to `/usr/local/lib/vibesensor`. An in-app update replaces only the server, not this
root side; the System Update page and `/api/health` (`root_side`) say when it is outdated. See
[Installing a release's root side](../../docs/operational-runbooks.md#installing-a-releases-root-side).

## HTTP and WebSocket surface

The routes are in `vibesensor/web/`. For every endpoint with its shapes and errors, open `/docs` on a
running server or run `python -m vibesensor.cli.http_api_schema_export`.
`python -m vibesensor.cli.ws_schema_export` prints the WebSocket payload. After changing either, run
`make sync-contracts`; CI fails when the committed contracts differ. The UI's side is in
[apps/ui/README.md](../ui/README.md).

- **The API has no version,** because the server and its UI always ship together. If other clients
  ever matter, start `/api/v1/` rather than adding compatibility code to these routes.
- **Errors** are `{"detail": ...}`:

| Status | Meaning |
|---|---|
| 400 | An invalid id or value |
| 403 | A change sent by another website ([why](../../docs/configuration_reference.md#local-mutation-safety)) |
| 404 | Unknown sensor, run or car |
| 409 | Not now: a recording, update, flash or analysis is in the way, or a location is taken |
| 422 | A request that does not validate, or a run whose analysis failed or does not exist |
| 503 | The sensor cannot be reached |

- **WebSocket:** a tick the server could not build arrives as `{"error": "payload_build_failed"}`.
- **Sensor presence:** `connected` stays true for 10 s after the last packet. A silent sensor is
  forgotten after 120 s.
- **Logs:** every response has an `X-Request-ID`; the log lines of that request carry it as
  `request_id`. Changed settings (`settings_change`) and recordings started or stopped
  (`run_lifecycle`) are logged as events.

## Reports

```bash
vibesensor-report path/to/history.db <run_id> --lang en --output report.pdf
```

See [report_pipeline.md](../../docs/report_pipeline.md).

## Updates

A device updates from GitHub release wheels, over Wi-Fi or USB internet. The code is in
`vibesensor/updates/`; `job.py` reads top to bottom as the update flow. How to inspect and revert a
device is in the [runbook](../../docs/operational-runbooks.md#update-and-revert-checks).

- **A/B slots.** Each release gets a fresh venv in `.venv/slots/<version>`; `.venv/current` points at
  the active one, and `bin`, `lib` and `pyvenv.cfg` go through it. The previous slot stays until the
  next update.
- **Offline install.** Dependencies come from the release's own wheel bundle
  (`vibesensor-wheelhouse-<version>-cp313-linux_armv7l.tar`), so a release can change them without a
  new image.
- **Tried before and after.** The new slot must first start as an isolated server while the old one
  keeps running. After the switch, the boot check (`boot_check.py`) goes back to the previous slot
  when the new version keeps crashing or does not work within 150 s, more for a large database.
  Sensor and device warnings do not count.
- **The boot check comes from the release that installed the slot,** so a broken version never judges
  itself. It uses only the standard library.
- **Flashing a sensor** erases it and writes the firmware with the Pi's current `ap.ssid` and `ap.psk`,
  so the sensor joins this hotspot. An update and a flash refuse to run at the same time.
- **Do not edit the installed `site-packages`,** except to repair an updater that no longer works. Then
  land the same fix here and run a normal update.
