# Technical debt review: The Newcomer (knowledge and onboarding debt)

## Overall verdict

I spent my first week following the docs literally, and most of what I checked is accurate: the Makefile targets, npm scripts, API routes, DB schema, config keys and file paths all match the code. The debt is in older "overview" paragraphs that newer rewrites did not reach. The worst one is `docs/metrics.md`, which gives severity thresholds the code does not use and points at a function that does not exist. `CONTRIBUTING.md` describes a configuration system (env-var overrides, a gitignored `config.yaml`) that I could not find in the code, and sends me four times to a "Commands" section that is not there. The page titled "Authoritative Protocol" has packet sizes but no field layout, so I would have to read `struct` format strings to write a parser. I would be nervous changing severity bands, the wire protocol or the config loader with only the docs to go on.

Method: I read the docs, then opened the code each claim points at. I ran `make` and `make doctor`. I also ran two scripts over every `*.md`: one checked that backticked paths exist, the other that backticked identifiers appear somewhere in the code. I did not run `make setup`, the tests, Docker or PlatformIO (wrong Python patch and Node major here, no Docker daemon, no `pio`).

Findings are ranked by how badly they would mislead someone.

---

### 1. `docs/metrics.md` severity bands and hysteresis do not match the code

- Severity: high
- Effort to fix: S
- Area: docs
- Evidence:
  - Doc `docs/metrics.md:554-560`: table "l1 10.0, l2 16.0, l3 22.0, l4 28.0, l5 34.0".
  - Code `apps/server/vibesensor/dsp/strength_bands.py:28-35`: `l0 0.0, l1 8.0, l2 16.0, l3 26.0, l4 36.0, l5 46.0`.
  - Doc `docs/metrics.md:562-563`: "`bucket_for_strength()` returns ... `None` if below all thresholds".
  - Code `strength_bands.py:58-67`: returns `"l0"`; docstring says "Always returns a non-None string".
  - Doc `docs/metrics.md:565-569`: "Hysteresis and persistence logic is handled in `severity.severity_from_peak()`: `HYSTERESIS_DB = 2.0`, `PERSISTENCE_TICKS = 3`, `DECAY_TICKS = 5`".
  - Code: no `severity` module, no `severity_from_peak`, and none of the three constants exist anywhere under `apps/`, `firmware/` or `tools/`. The only hysteresis constant is `HYSTERESIS_C` for SoC temperature in `apps/server/vibesensor/power/monitor.py:69`.
  - The doc also contradicts itself: `docs/metrics.md:119` says "the elevated strength band (L3, 26 dB)" and `:293` says "Negligible (below 8 dB above the floor)", which are the code's values.
- Why it is debt: `README.md:44-45` names this file as the place for "unit rules and vibration-metric definitions used throughout the repo". Four of five thresholds are wrong, the `l0` band is missing, and I would go looking for hysteresis that is not there. Anyone tuning or explaining a band from this section gets wrong numbers.
- Suggested remedy: Rewrite the "Severity Bands" section from `BANDS` (six bands, `l0` return). Delete the hysteresis paragraph, or say plainly that no band hysteresis exists.

### 2. `CONTRIBUTING.md` "Configuration" describes a config system the code does not have

- Severity: high
- Effort to fix: S
- Area: docs
- Evidence:
  - Doc `CONTRIBUTING.md:152-154`: "Values are merged in this order (later wins): 1. Built-in defaults 2. `config.yaml` — local overrides (gitignored; mostly empty by default) 3. Environment variables — override individual keys at runtime".
  - Code `apps/server/vibesensor/app/config_loader.py:89-104`: precedence is `DEFAULT_CONFIG -> YAML override file -> typed validation`; the loader never reads the environment.
  - Code `apps/server/vibesensor/common/process_settings.py:29-39`: the env vars that exist (`VIBESENSOR_CONFIG_PATH`, `VIBESENSOR_SERVE_STATIC`, updater paths) are separate process settings. None overrides a YAML key.
  - `docs/configuration_reference.md:25-29` gives the correct load order, so the two docs disagree.
  - "gitignored": `git check-ignore apps/server/config.yaml` exits 1. `.gitignore:59-67` has no entry for it.
  - Doc `CONTRIBUTING.md:160`: "`config.dev.yaml` | Native-dev overrides (port 8000, no GPS, relative paths)". The file (`apps/server/config.dev.yaml:4-8`) sets only `server.port` and `gps.gps_enabled`.
  - Doc `CONTRIBUTING.md:167-171`: "`cp apps/server/config.dev.yaml apps/server/config.yaml` ... The file is gitignored, so your local changes won't affect others."
- Why it is debt: Following the quick start leaves an untracked `apps/server/config.yaml` that `git add -A` would commit. I would also waste time trying to override a key with an environment variable. `README.md:162` and `CONTRIBUTING.md:47-48` tell me to pass `--config apps/server/config.dev.yaml` instead, so the copy step has no purpose in the documented flow.
- Suggested remedy: Replace the section with a two-line pointer to `docs/configuration_reference.md` and the `--config` flag. Either gitignore `apps/server/config.yaml` or drop the copy step.

### 3. The "Authoritative Protocol" doc has no field layout, and omits one command id

- Severity: high
- Effort to fix: M
- Area: docs
- Evidence:
  - Doc `README.md:308`: "Full field layout: [docs/protocol.md](docs/protocol.md)."
  - Doc `docs/README.md:44`: "`docs/protocol.md` | UDP and WebSocket protocol details between ESP32 and server."
  - `docs/protocol.md:28-38` lists only byte sizes ("HELLO fixed bytes ... `21`", "CMD sync clock bytes: `33`"). No field names, order or types for any packet, and nothing about WebSocket.
  - The layout exists only as format strings in `apps/server/vibesensor/ingest/protocol_wire.py:27-35` (`HELLO_BASE = struct.Struct("<BB6sHHHB")`, `CMD_SYNC_CLOCK_STRUCT = struct.Struct("<BB6sBIQqI")`) and in `firmware/esp/lib/vibesensor_proto/`.
  - `docs/protocol.md:26` lists "CMD identify id: `1`" but not the sync-clock command, although `protocol_wire.py:23` has `CMD_SYNC_CLOCK = 2` and the doc gives its packet size at `:35`. The generator imports only `CMD_IDENTIFY` (`tools/config/generate_contract_reference_doc.py:12`).
  - `README.md:299-305` "Protocol Summary" has five message types and stops at DATA_ACK. `protocol_wire.py:18` has `MSG_HELLO_ACK = 6`, and `docs/protocol.md:43-45` says firmware will not send DATA without it. The README's HELLO row (`:301`) omits sample rate, frame size, queue-overflow drops and capabilities (`ingest/protocol_messages.py:17-24`).
  - `docs/protocol.md:3` says "This document is generated from code", but the two field lists at `:63-77` are hand-typed lists in the generator (`generate_contract_reference_doc.py:44-56`). The "Shared report summary fields" are `samples_v2` column names, not report fields.
  - Firmware `firmware/esp/include/vibesensor_contracts.h:7-9` defines `VS_FIELD_VIBRATION_STRENGTH_DB`, `VS_FIELD_STRENGTH_BUCKET` and `VS_FIELD_PEAK_HZ`. Nothing in the repo uses them, and `peak_hz` is not in the doc's shared list. The header comment at `:3-5` says they must be kept aligned.
- Why it is debt: Three firmware guidance files tell me to "keep firmware aligned with `docs/protocol.md`" (`firmware/esp/AGENTS.md:5`, `.github/instructions/firmware.instructions.md:7`, `firmware/esp/README.md:24-25`). The doc cannot tell me what to align to. To add a HELLO field I would have to diff a Python format string against C++ by hand.
- Suggested remedy: Have the generator emit a field table per packet (name, type, offset) from a declarative layout next to the `Struct`s, and add `CMD_SYNC_CLOCK`. Add HELLO_ACK to the README table. Delete the unused `VS_FIELD_*` macros and the hand-typed field lists, or generate them from real sources.

### 4. `apps/server/README.md` state, config and runtime-file sections are stale

- Severity: medium
- Effort to fix: S
- Area: docs
- Evidence:
  - Doc `apps/server/README.md:50-52`: "`AppConfig` ... owns YAML-backed deployment configuration ... such as network bindings, processing budgets, and update paths."
  - Doc `apps/server/README.md:187-189`: "key-by-key operator reference across the `ap`, `server`, `udp`, `processing`, `logging`, `gps`, and `update` sections".
  - Code `apps/server/vibesensor/app/config_defaults.py:15-36`: sections are `ap, server, udp, logging, gps, recording`. `docs/configuration_reference.md:39-41` lists `processing.*` and `update.rollback_dir` as old keys that are now ignored with a warning.
  - Doc `apps/server/README.md:77-78`: "History persistence now uses a shared SQLite lifecycle engine plus narrow run, settings-snapshot, and client-name repositories."
  - `docs/history_db_schema.md:17` says the opposite: "`history/` ... is one synchronous repository over stdlib `sqlite3`". `apps/server/vibesensor/history/` has no engine or repository classes, only `HistoryDB` in `history_db.py`.
  - Doc `apps/server/README.md:254-256`: "Common runtime files under `apps/server/data/`": `history.db`, `metrics.jsonl`, `clients.json`. No code under `apps/server/vibesensor` mentions `metrics.jsonl` or `clients.json`.
  - Files the server does write next to the DB are not listed: `raw-runs/` (`history/raw_capture_store.py:43`), `clock_state.json` and `power_state.json` (`app/composition.py:204,212`), `app.log`, `history-db-backups/`.
  - Doc tree `apps/server/README.md:108-119` lists `config.yaml` (not in the repo) and omits `config.pi.yaml`, `root-helpers/`, `tests_e2e/` and `Dockerfile`.
  - `apps/server/config.docker.yaml:2`: "keeps rollback data in container-local storage". The file sets only port and GPS.
  - Doc `apps/server/README.md:9`: "AI repo maps and runbooks: `docs/ai/`". That folder holds only `repo-map.md`; the runbooks are `docs/operational-runbooks.md`.
- Why it is debt: This README is where the root README sends me for "configuration" (`README.md:255`). It tells me config sections exist that the loader ignores, describes a persistence design that is not in the tree, and names data files I would look for in vain.
- Suggested remedy: Update the three paragraphs and the tree from `config_defaults.py`, `history/` and `composition.py`. Fix the Docker config comment.

### 5. `.gitignore` covers runtime files the server no longer writes, and misses the ones it does

- Severity: medium
- Effort to fix: S
- Area: tooling
- Evidence:
  - `.gitignore:60-66` ignores `apps/server/data/*.csv`, `*.jsonl`, `*.log`, `*.db`, `*.db-shm`, `*.db-wal`, `clients.json`.
  - `git check-ignore` reports these as NOT ignored: `apps/server/data/raw-runs/<run>/...`, `apps/server/data/clock_state.json`, `apps/server/data/power_state.json`, `apps/server/data/history-db-backups/*`.
  - Code writes them next to the history DB: `history/raw_capture_store.py:43,105` (`raw-runs`), `app/composition.py:135-140,204,212` (per-boot state files). The default DB path is `data/history.db` relative to the config file (`config_defaults.py:28`, `config_loader.py:112`), so `--config apps/server/config.dev.yaml` puts them in `apps/server/data/`. `docker-compose.yml:9` mounts the same folder.
- Why it is debt: After the documented native quick start and one recording, `git status` would show raw accelerometer files and state JSON as untracked. I have not run a recording to see this happen; it follows from the paths above. A newcomer cannot tell whether these are meant to be committed.
- Suggested remedy: Ignore `apps/server/data/*` with a `.gitkeep` exception, as the repo already does for `infra/pi-image/pi-gen/out/`.

### 6. `CONTRIBUTING.md` points four times at a "Commands" section that does not exist

- Severity: medium
- Effort to fix: S
- Area: docs
- Evidence:
  - Doc `CONTRIBUTING.md:21`: "Full command reference: `.github/copilot-instructions.md` § "Commands"". Repeated at `:93-95`, `:112-114` and `:131-132` ("the PR-watcher command from ... § "Commands""). Also `apps/server/README.md:456-457` and `docs/README.md:13` ("... and common commands").
  - Target `.github/copilot-instructions.md` headings are: "Guidance stack" (`:3`), "Repo invariants" (`:13`), "Backend/domain boundaries" (`:24`), "Validation router" (`:32`), "PR/CI flow" (`:44`). There is no "Commands" heading.
  - `CONTRIBUTING.md:3` calls itself "the human-facing guide", yet its command reference is the file whose first line says it is "the canonical AI guidance entrypoint" (`.github/copilot-instructions.md:1`).
- Why it is debt: The human guide has no command list of its own and its pointer is dead. I had to guess that "Validation router" was meant, then discover that `docs/testing.md` is the fuller list.
- Suggested remedy: Point these links at `docs/testing.md` ("Quick router" and "Command tiers") and name the copilot section correctly where it is still wanted.

### 7. `make doctor` on a fresh clone blames a missing `.venv` instead of the real problem

- Severity: medium
- Effort to fix: S
- Area: tooling
- Evidence:
  - Doc `README.md:103`: "Run `make doctor` after cloning to validate the pinned toolchain". `CONTRIBUTING.md:25`: "Before the first bootstrap, run `make doctor`".
  - What I got, with no `.venv` and Python 3.13.18 installed: `[FAIL] /home/user/VibeSensor/.venv/bin/python: unable to read version: [Errno 2] No such file or directory`.
  - Code `tools/dev/check_prerequisites.py:58`: `.venv/bin/python` is always the first candidate. At `:76-78` an absolute path is used without checking it exists, so it always records an error before setup. At `:110-111` the function reports `candidate_errors[0]`, which is that `.venv` error. The useful message ("found 3.13.18; expected 3.13.5 (see .python-version)") is recorded second and never printed.
- Why it is debt: The docs say to run this before `make setup` creates `.venv`. Whenever the host Python is not the exact patch pin, the first thing a newcomer sees is an error about a file that is not supposed to exist yet. With the exact `3.13.5` installed the check passes, so this only bites on a mismatch, which is the case the tool exists for.
- Suggested remedy: Skip the `.venv` candidate when the file does not exist, and report the last or most specific candidate error.

### 8. `docs/domain-model.md` is built around types that do not exist

- Severity: medium
- Effort to fix: M
- Area: docs
- Evidence:
  - Doc `docs/domain-model.md:34` lists `RunMetadataSnapshot` first among "seven ... supporting typed internal concepts"; it appears again at `:75, :141, :201, :242, :270, :311, :335`.
  - Code: no `RunMetadataSnapshot` anywhere. The run metadata type is `RunMetadata` in `apps/server/vibesensor/recording/run_schema.py:161`, which is not in `domain/`.
  - Doc `docs/domain-model.md:54, :83, :224, :282, :357-358` discuss `HistoryRecord` ("`Report` communicates conclusions; `HistoryRecord` archives state"). No `HistoryRecord` in code; history uses `HistoryRunListEntry` (`history/records.py:42`) and others. I found no `class Report` either.
- Why it is debt: `.github/instructions/backend.instructions.md:4` and `apps/server/AGENTS.md:6` send me here "for the full domain graph". I cannot grep my way from this doc to the code for three of its named concepts. The file reads like a design proposal, but nothing marks it as one. `docs/designs/` has a status-header rule (`.github/copilot-instructions.md:10`); this file sits outside it.
- Suggested remedy: Rename the concepts to the real classes with module paths, or drop them. If parts are aspirational, say so.

### 9. Port 80 silently falls back to 8000, and the config reference does not say so

- Severity: medium
- Effort to fix: S
- Area: backend
- Evidence:
  - Doc `docs/configuration_reference.md:75`: "`server.port` | `80` | TCP port for HTTP/UI traffic. ... Dev configs typically override this to `8000`." No mention of a fallback.
  - Code `apps/server/vibesensor/app/serve.py:34`: `BACKUP_SERVER_PORT = 8000`. At `:92-110`, a bind error on port 80 is logged and the server starts on 8000 instead. The special case applies only when the configured port is exactly 80 (`:93`).
  - The only doc hint is `docs/operational-runbooks.md:597`: "use `http://127.0.0.1:8000` as the dev fallback".
- Why it is debt: Running `vibesensor-server` without `--config` as a normal user appears to work, but on a port the config does not name. On a Pi, a port-80 conflict would leave the hotspot URL `http://10.4.0.1` dead while the service looks healthy. The repo's own rule is "Do not add ... fallback paths" (`.github/instructions/general.instructions.md:18`), so I cannot tell if this is intended.
- Suggested remedy: Document the fallback in the `server.port` row, or remove it and fail loudly.

### 10. `docs/ai/repo-map.md` still describes three import contracts; the code has one strict layer order

- Severity: medium
- Effort to fix: S
- Area: docs
- Evidence:
  - Doc `docs/ai/repo-map.md:57-63`: "Enforced by the import-linter contracts" with three rows: "Layers: `cli`/`simulator` > `app` > `web` > feature packages > `domain`/`common`", "Live path stays light", "Reports never run analysis".
  - Code `apps/server/pyproject.toml:158-180`: one `layers` contract that orders every feature package (`analysis` > `report` > `history` > `summary` > `recording` > `live` > `ingest | dsp` > `power | settings | updates | hotspot` > `clock | speed`).
  - `.github/copilot-instructions.md:30` and `apps/server/README.md:34-42` give the full order. `TECHNICAL_DEBT_LOG.md` ("One layered import-linter contract instead of three") lists the docs it updated; `repo-map.md` is not among them.
- Why it is debt: The repo map lumps everything into "feature packages", so it suggests `settings` may import `history`, or `ingest` may import `dsp`. `make lint` would reject both. Two guidance files that claim the same authority disagree.
- Suggested remedy: Replace the table with the one-line layer order, or a pointer to `pyproject.toml`.

### 11. `README.md` describes Git hooks that are not the ones in `.githooks/`

- Severity: low
- Effort to fix: S
- Area: docs
- Evidence:
  - Doc `README.md:365-368`: "The privacy guard scans staged and pushed additions for high-confidence secret material and sensitive local-only files. Hooks prefer `.venv/bin/python` after `make setup`, then fall back to `python3` or `python`".
  - Code `.githooks/pre-commit:4-9` and `.githooks/pre-push:4-7`: plain bash that runs `gitleaks`, or prints a warning and exits 0 when gitleaks is missing. No Python at all.
  - `CONTRIBUTING.md:76-78` describes the gitleaks hooks correctly, so the two top-level docs disagree. `CONTRIBUTING.md:192` still says "Privacy hook failure".
- Why it is debt: The README implies the hooks work once `.venv` exists. In fact they do nothing unless I install gitleaks, which the README never mentions.
- Suggested remedy: Replace the README bullets with a one-line pointer to the CONTRIBUTING section.

### 12. `docs/history_db_schema.md` opens with a DB location and CLI flag that do not exist

- Severity: low
- Effort to fix: S
- Area: docs
- Evidence:
  - Doc `docs/history_db_schema.md:4-5`: "a single SQLite file located at `~/.vibesensor/history.db` (or the path specified by `--data-dir`)".
  - Code `apps/server/vibesensor/app/config_defaults.py:28`: default `"history_db_path": "data/history.db"`; the Pi uses `/var/lib/vibesensor/history.db` (`apps/server/config.pi.yaml:6`). `vibesensor-server` takes only `--config` and `--reload` (`apps/server/vibesensor/app/serve.py:124-129`). `--data-dir` appears nowhere else in the repo.
- Why it is debt: It is the first sentence of the schema doc and sends me to the wrong directory. The rest of the file matches `db_schema.py`: every column, index and pragma I checked.
- Suggested remedy: Replace with "`logging.history_db_path` (default `data/history.db` next to the config file; `/var/lib/vibesensor/history.db` on the Pi)".

### 13. One concept, three names: "client", "sensor" and "MAC"

- Severity: low
- Effort to fix: L (rename) or S (glossary)
- Area: backend
- Evidence:
  - Wire, registry and API say "client": `ingest/protocol_messages.py:17` (`client_id: bytes`), `/api/clients/{client_id}/identify` (`web/clients.py:85`), firmware `kClientName` (`firmware/esp/src/runtime_config.h:12`).
  - The UI page is `apps/ui/src/pages/sensors/`. Settings key the same thing by MAC: `sensors_by_mac` (`web/clients.py:145`), "`sensorsByMac`" (`docs/history_db_schema.md:148`).
  - Docs have to translate: `docs/history_db_schema.md:79` "`client_id` | TEXT | Sensor MAC address (hex)"; `docs/testing.md:41` "Simulator sensor ids are deterministic per index (`sim_client_ids`)".
  - No glossary exists (no `*.md` in the repo contains the word).
  - Related naming that puzzled me: the history DB path lives under the `logging` config section (`config_defaults.py:27-28`), and the only samples table is `samples_v2` at schema version 15 (`history/db_schema.py:17,38`).
- Why it is debt: I could not tell at first whether a "client" was a browser, a WebSocket subscriber or a sensor node. Three identifiers for one 6-byte MAC make searching unreliable.
- Suggested remedy: Add a short glossary to `docs/README.md` (client = sensor node, `client_id` = MAC hex, run = recording, strength bucket = band). Rename only if a larger change touches those seams anyway.

### 14. Guidance is spread over many overlapping files, and the index omits some

- Severity: low
- Effort to fix: M
- Area: docs
- Evidence:
  - There are 6 `AGENTS.md` files, `.github/copilot-instructions.md`, 7 `.github/instructions/*.md`, `docs/ai/repo-map.md`, `CONTRIBUTING.md` and `docs/testing.md`: about 9,400 words of workflow guidance before any product docs. The READMEs and `docs/` add roughly 80,000 more.
  - The backend validation recipe ("`make lint`, `make typecheck-backend`, targeted `pytest`") is restated in `.github/copilot-instructions.md:36`, `.github/instructions/backend.instructions.md:24`, `apps/server/AGENTS.md:8`, `docs/testing.md:7` and `docs/operational-runbooks.md:586-590`. The PR/CI flow is written out in both `.github/copilot-instructions.md:44-48` and `.github/instructions/general.instructions.md:38-43`.
  - `docs/README.md:3-4` says it lists "Every user-facing documentation file in the repository". It omits `docs/simulator_realism.md` (397 lines, cited from `docs/testing.md:68-69`), `SECURITY.md`, `TECHNICAL_DEBT_LOG.md` and all six `AGENTS.md` files.
  - `docs/README.md:83` calls `firmware/esp/HARDENING.md` "Firmware security hardening notes". The file is a reliability changelog ("What was fixed", `HARDENING.md:7`) and names functions that no longer exist (`read_samples()`, `parse_mac()` at `:80,:85`).
  - `docs/testing.md:3` says "Keep this concise", but lines 59-72 are single bullets of several hundred words each.
  - `README.md:83`: "Each component has its own README". `tools/` and `infra/` (above `pi-gen/`) have none.
  - `firmware/esp/README.md:31-48` project tree omits `runtime_sample_handoff.*` (described at `:56`), `lib/reliability/`, `include/vibesensor_contracts.h` and `test/`.
- Why it is debt: Findings 6 and 10 are what this duplication produces: one copy gets updated and the others do not. A newcomer cannot tell which of five places is authoritative for "what do I run before pushing".
- Suggested remedy: Keep each recipe in one file (`docs/testing.md`) and make the others one-line pointers. Add the missing files to the index and relabel `HARDENING.md` as a historical fix log.

---

## Things I checked and found fine

- **Owner decisions and paid debt:** I skimmed `TECHNICAL_DEBT_LOG.md` first and raised none of its "Owner decisions" or already-fixed items.
- **Make targets:** every `make <target>` named in the docs exists in the `Makefile`. Bare `make` prints the menu as `README.md:104` says.
- **npm scripts:** every `npm run <script>` named in any `*.md` exists in `apps/ui/package.json`.
- **File paths:** every backticked path in the READMEs, `docs/`, AGENTS files and `.github/` guidance resolves to a real file, apart from the items above and deliberate runtime or placeholder paths.
- **API routes:** every `/api/...` route named in docs exists in `apps/server/vibesensor/web/`. The one slip is `{id}` for `{car_id}` at `docs/user_journeys.md:343`.
- **DB schema:** `docs/history_db_schema.md` tables, columns, indexes, pragmas, batch sizes, schema version 15 and the 1 GiB floor match `history/db_schema.py`, `history_db.py` and `app/composition.py`. Only the opening sentence is wrong (finding 12).
- **Configuration reference:** every key and default in `docs/configuration_reference.md` matches `app/config_defaults.py` and `config_schema.py`, and the unsupported-key warning text matches `config_loader.py`.
- **Protocol numbers:** `docs/protocol.md` message ids, byte sizes and ports match `protocol_wire.py`, `vibesensor_proto.h` and `vibesensor_contracts.h`. The gaps are what the doc leaves out (finding 3).
- **CLIs:** the `vibesensor-sim` flags and scenario names in `README.md`, the `vibesensor-report` arguments and the `pyproject.toml` console scripts all exist.
- **CI table:** job names, shard counts and commands in `docs/testing.md` match `.github/workflows/ci.yml`.
- **Runtime support matrix:** `.python-version` (3.13.5) and `.nvmrc` (26) match what the matrix states.
- **Design docs:** the only file in `docs/designs/` carries a `Status: Superseded` header that agrees with `docs/README.md:50`.
- **UI and Pi-image READMEs:** the architecture section of `apps/ui/README.md` (pages, stores, contract-sync files) and the commands and paths in the first 75 lines of `infra/pi-image/pi-gen/README.md` match the tree. I did not read the rest of either file line by line.
- **Not checked:** `docs/analysis_pipeline.md`, `order_tracking.md`, `run_lifecycle.md`, `intake_buffering.md`, `time_alignment.md`, `user_journeys.md` and `operational-runbooks.md` got only the automated path and identifier scan, which found nothing beyond what is listed.
