# Repo map

Who owns what, for when `rg`, file names, imports and tests do not answer it. Rules live in `.github/copilot-instructions.md` and `.github/instructions/`.

## Entry points

- Backend: `apps/server/vibesensor/app/serve.py` (the `vibesensor-server` Granian supervisor) -> `app/bootstrap.py` -> `app/composition.py` (wires every service); HTTP routes are assembled in `web/router.py`; other commands in `cli/`.
- UI: `apps/ui/src/main.tsx` -> `app.tsx` (shell).
- Simulator: `apps/server/vibesensor/simulator/sim_sender.py`.
- Firmware: `firmware/esp/src/main.cpp`.
- Pi image: `infra/pi-image/pi-gen/build.sh`.

## Backend package ownership

One package per feature under `apps/server/vibesensor/`; each owns its types, logic, and persistence glue. Their import order is in `.github/copilot-instructions.md`.

| Package | Owns |
|---|---|
| `app/` | Bootstrap, config loading, composition root, runtime lifecycle, liveness watchdog. |
| `web/` | HTTP/WebSocket routes, request/response models, middleware, the `/api/health` serialiser. |
| `ingest/` | UDP wire protocol, data receiver and control plane, clock sync, sensor registry. |
| `live/` | Signal processor, processing loop, live WebSocket payload and broadcaster. |
| `dsp/` | FFT, order bands, dB strength math, the order-line significance rule. |
| `recording/` | `RunRecorder`, raw-capture writer, run metadata and sample codecs, capture readiness, the guided brake step. |
| `analysis/` | Post-run diagnostics (`orders/`, `peaks/`, `diagnosis/`), raw replay, and the post-analysis worker. |
| `summary/` | The persisted analysis-summary contract, read by history, report and web. |
| `report/` | The PDF of a stored run and History's insights response. |
| `health/` | The system health verdict and the runtime state it judges. |
| `history/` | `HistoryDB` (SQLite), setting an unopenable DB aside, history queries, exports. |
| `settings/` | Persisted car, sensor, speed-source, analysis and UI settings; the car library. |
| `speed/` | GPS (gpsd), Bluetooth OBD (`obd/`), choosing the speed source. |
| `updates/` | App and firmware updater, releases, Wi-Fi uplink. |
| `hotspot/` | Fixed hotspot settings and the captive-portal probe hosts. |
| `clock/` | Sets the RTC-less Pi's clock from the browser, says whether it is trusted, re-dates runs started before that. |
| `power/` | Undervoltage and SoC temperature. |
| `simulator/` | Sensor simulator and WebSocket smoke client. |
| `domain/` | Core value objects ([domain-model.md](../domain-model.md)). |
| `common/` | JSON, time, logging, errors, units, the privileged helper client, the root-side stamp check. |

Outside the package, `apps/server/root-helpers/` holds the scripts root runs; `scripts/install_systemd_units.sh` copies them to `/usr/local/lib/vibesensor`.

## UI

- `apps/ui/src/pages/<page>/`: component, store and pure helpers of one page.
- `apps/ui/src/app_store.ts`, `settings_store.ts`, `live_store.ts`: state the pages share (shell, cars and speed source, live data).
- `apps/ui/src/ws.ts` -> `live_transport.ts` -> `live_store.ts`: the live feed.
- `apps/ui/src/api/<group>.ts`: one module per server route group, typed by `src/generated/`.

## Other owners

- Firmware build identity: `tools/firmware/firmware_build_version.py`; the server's side: `apps/server/vibesensor/domain/sensor_firmware.py`.
- Generated contracts: `tools/config/sync_contracts.py`.
- Car data: `apps/server/vibesensor/data/vehicle_configurations/`; its checks: `tools/car_library/`.
- Release and wheelhouse builds: `tools/release/main_release.py`.
