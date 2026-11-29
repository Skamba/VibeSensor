# Workstream F: "client" renamed to "sensor"

Finding: NEW-13 ([newcomer review](../reviews/newcomer.md), "One concept, three
names"). The owner chose the rename over a glossary and approved breaking
changes with no compatibility aliases.

## What was renamed

Wherever "client" meant a sensor node, it is now "sensor":

- **Modules and files** (`git mv`): `ingest/client_metadata.py` ->
  `ingest/sensor_metadata.py`, `ingest/client_payloads.py` ->
  `ingest/sensor_payloads.py`, `simulator/sim_client.py` ->
  `simulator/sim_sensor.py`, `web/clients.py` -> `web/sensors.py`,
  `web/models/clients.py` -> `web/models/sensors.py`, `apps/ui/src/api/clients.ts`
  -> `apps/ui/src/api/sensors.ts`, and ten test modules (full list in `MOVES` in
  the script).
- **Python identifiers**: `ClientRegistry` -> `SensorRegistry`, `ClientRecord`
  -> `SensorRecord`, `ClientBuffer` -> `SensorBuffer`, `SimClient` ->
  `SimSensor`, `ClientMetadataManager` -> `SensorMetadataManager`,
  `ClientApiRow` -> `SensorApiRow`, `HistoryDB.list/upsert/delete_client_name`
  -> `..._sensor_name`, `SensorFrame.client_id/client_name` ->
  `sensor_id/sensor_name`, `RawCaptureChunk/...Manifest.client_id` ->
  `sensor_id`, `SampleColumns.clients()` -> `sensor_ids()`, and every
  `client_id`, `client_ids`, `active_client_ids` and similar name.
- **HTTP routes**: `/api/clients` -> `/api/sensors`,
  `/api/clients/{id}/identify|location` -> `/api/sensors/{sensor_id}/...`,
  `DELETE /api/clients/{id}` -> `/api/sensors/{sensor_id}`,
  `/api/client-locations` -> `/api/sensor-locations`; OpenAPI tag `sensors`.
- **HTTP and WebSocket payload fields**: `clients` -> `sensors` (sensor list,
  WS payload, `spectra.sensors`, health `ingest.sensors`),
  `selected_client_id` -> `selected_sensor_id`, the `/ws?sensor_id=` query
  parameter and the `{"sensor_id": ...}` selection message,
  `tracked_clients`/`affected_clients`/`frame_loss_clients` ->
  `..._sensors`, the history CSV export columns `sensor_id`/`sensor_name`.
  Generated UI contracts and `docs/protocol.md` regenerated
  (`make sync-contracts`).
- **UI**: code, tests, i18n keys (`actions.remove_sensor_confirm`,
  `actions.remove_sensor_failed`, `settings.update.health.affected_sensors`).
- **Simulator and tools**: `vibesensor-ws-smoke --min-sensors` (was
  `--min-clients`; `Makefile` updated), simulator targeting and commands.
- **Firmware**: identifiers only (`kClientName` -> `kSensorName`,
  `kClientIdBytes` -> `kSensorIdBytes`, `client_id` parameters); the generated
  native fixtures (`kHelloSensorId` and the rest) were regenerated.
- **Docs**: READMEs, `docs/`, `.github/instructions/backend.instructions.md`,
  `docs/ai/repo-map.md`.

## What was kept, and why

- **SQLite names**: the `samples_v2.client_id`/`client_name` columns and the
  `client_names` table with its `client_id` key. The history DB has no
  migrations (a schema change moves the DB aside), so the code maps at the
  persistence edge: `history/sample_store.py` (`_STORED_COLUMN_OF`) for the
  sample columns, `history/history_db.py` for `client_names`. The
  `history/db_schema.py` file is not touched. `docs/history_db_schema.md` says
  this next to the samples table.
- **Persisted JSON keys**: raw-capture manifest and checkpoint files (and the
  manifest JSON in `runs.raw_capture_manifest_json`) keep `"client_id"`:
  `recording/raw_capture.py` declares `StoredSensorId = Annotated[str,
  Field(alias="client_id")]`, and `JsonContract.to_json_object` now dumps by
  alias, so new files keep the stored key and older ones still load.
  `recording/run_metadata.py` still reads the old `client_id`/`client_name`
  keys of sensor snapshots in older run metadata. Stored analyses and the
  settings snapshot had no "client" keys.
- **UDP wire layout**: byte layout unchanged; only names changed. The protocol
  fixtures check and the firmware native tests pass on unchanged byte values.
- **Other meanings of "client"**: FastAPI `TestClient`, httpx clients, the
  GitHub API client, the updater HTTP client, WebSocket connections and
  subscribers (`WsClient`, `createWsClient`, "WebSocket client gone",
  `_CLIENT_GONE_EXCEPTIONS`), the privileged-helper client, the OBD admin
  client, gpsd clients and the `gpsd-clients` package, NTP client, browser DOM
  `clientX`/`clientWidth`/`getBoundingClientRect`, `vite/client`, captive-portal
  host `clients3.google.com`, and prose such as "client-side UI code" and
  "non-browser local clients".
- `apps/server/data/clients.json` in `.gitignore`/`.dockerignore` and
  `apps/server/README.md`: a legacy file name, left for workstream E (NEW-6).
- `docs/audit/` and `TECHNICAL_DEBT_LOG.md`: history, not rewritten.

No root-side file (`root-helpers/`, `scripts/`, `systemd/`) changed, so
`ROOT_SIDE_DIGEST` is unchanged.

## The rename script

`tools/dev/rename_client_to_sensor.py` does the mechanical part and is
re-runnable (a second run changes nothing; `--check` lists what is left,
`--check --collisions` new names a file already uses, `--check --kept` every
remaining "client"). After running it, run `ruff check --fix --select I` and
`ruff format` in `apps/server`, `npm run format` in `apps/ui`,
`make sync-contracts` and `python tools/firmware/generate_protocol_contract_fixtures.py`.

Hand edits the script does not make (re-apply them if a merge takes another
branch's version of these files and re-runs the script):

- `history/sample_store.py`: `_STORED_COLUMN_OF` and `_stored_columns()`.
- `history/history_db.py`: the comment on the `client_names` methods.
- `recording/raw_capture.py` (`StoredSensorId`) and its use in
  `history/raw_capture_store.py` (`_CheckpointSensor.sensor_id`).
- `common/json_contract.py`: `by_alias=True` in `to_json_object`.
- `tests/history/test_sample_row_decoding.py`: `_SENSOR_NAME_COLUMN`, the
  stored column a hand-built row uses.
- `tests/hygiene/test_sample_column_alignment.py`: compares `SensorFrame`
  fields and export columns with the DDL under their stored names
  (`_stored_columns`).
- `tests/recording/test_raw_capture_codec.py`: asserts a manifest writes the
  stored key `client_id`.

## Validation

All run on the final tree:

- `make lint`, `make typecheck-backend`: pass.
- `make sync-contracts`: regenerated, no further diff; `make ui-typecheck`,
  `make ui-lint`: pass.
- `make ui-test`: 282 passed.
- `python tools/firmware/generate_protocol_contract_fixtures.py --check`: pass
  (fixture names regenerated, byte values unchanged).
- `make test`: 4,070 passed.
- `make test-e2e`: 27 passed. One run while `make test` was running at the same
  time failed `test_recording_auto_stops_at_the_configured_cap_e2e` (timing
  under load); it passed alone and in a full re-run.
- `npm run test:smoke` (Playwright, laptop-light): 74 passed, with the
  installed Chromium 1243 linked under the name Playwright 1248 expects.
- Firmware: `pio run` (m5stack_atom) succeeded and `pio test -e native` passed
  70 test cases, with PlatformIO Core 6.2.0 from PyPI (the preinstalled
  6.2.0.post1 rejects the pinned espressif32 platform as incompatible).
- The script, run on the pre-rename tree, then run again: the second run
  changes nothing; `--check` reports nothing left.
