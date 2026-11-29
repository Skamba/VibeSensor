# Technical-debt review: The Minimalist

## Verdict

This repo has been swept many times, and it shows: the symbol-level scans come back almost empty, the docs barely repeat each other, and the tests assert things. What is left is quieter and deeper. It is data that is computed, stored, typed, served and fixture-mocked, and then read by no one. The biggest example is roughly 500 lines of analysis that fill sections of the persisted summary which neither the PDF, the History API projection nor the UI ever opens. Next to it sits a "diagnostic case" aggregate whose only output is a random id and a database column that production never writes. Delete what nobody reads, and the rest of the code gets easier to believe.

Commit reviewed: `4546abe`. Nothing in the repo was modified. `vulture`, `knip` and `deptry` are not installed here (no `.venv`, no `node_modules`), so the scans are my own AST and ripgrep passes; each finding lists the search that backs it. Git history is shallow (50 commits), so I could not date when things became unused.

Findings are ranked by maintenance cost.

---

### 1. The analysis summary persists and serves sections that nothing reads
- Severity: high
- Effort to fix: M
- Area: backend (analysis, summary), ui (generated contract, fixtures)
- Evidence:
  - `apps/server/vibesensor/analysis/summary_payload.py:170` (`record_length`), `:231` (`sensor_locations_connected_throughout`), `:237-244` (`data_quality`), `:245` (`plots.peaks_table`) write these keys.
  - `data_quality` is built by `summary/data_quality_payload.py` (94 lines) against `summary/data_quality_contracts.py` (88 lines), from `analysis/statistics.py:36 compute_accel_statistics`. The only other use of those statistics is `sat_count` at `analysis/run_analysis.py:121`.
  - `plots.peaks_table` is built by `analysis/peaks/table.py` (240 lines: `top_peaks_table_rows`, `annotate_peak_rows_with_order_labels`), called only from `analysis/run_analysis.py:128-129`. It is step 12 of `docs/analysis_pipeline.md:145`.
  - Search: `rg "peaks_table|data_quality|record_length|sensor_locations_connected_throughout"` over `apps/server/vibesensor` and `apps/ui/src` (excluding `generated/`). Every hit is the writer, the TypedDict contract, or a local variable. No hit in `vibesensor/report/`, `vibesensor/history/`, `vibesensor/web/` or any non-generated UI file. An AST count of string constants confirms each key occurs exactly once in the backend (the write).
  - Outside the package the only hits are fixtures and writer tests: `apps/ui/tests/history_payload_test_support.ts:158,227,235`, `apps/server/tests/test_support/report_helpers.py:54,61`, `apps/server/tests/summary/test_summary_payloads.py:44-45`, `tests/analysis/test_peak_findings.py`.
  - Related: `summary/analysis_views.py:125-126` declares `median_relative_to_run_noise` and `p95_relative_to_run_noise`; `rg -w` finds them only there and in `apps/ui/src/generated/http_api_contracts.ts`. Nothing produces or reads them.
- Why it is debt: about 500 lines of production code, an extra pass over every sample of every run on a Pi, bytes in every stored analysis, required keys in the HTTP contract, and fixtures in both test suites, all for values with no consumer. The contract marks `data_quality`, `record_length` and `sensor_locations_connected_throughout` as `Required`, so every test double must invent them.
- Suggested remedy: confirm with the owner that the run-export ZIP (which includes the stored analysis JSON) is not a deliberate consumer, then drop the four sections, `peaks/table.py`, the two `data_quality_*` modules and the unused statistics, and bump `PERSISTED_ANALYSIS_SCHEMA_VERSION`. The existing startup re-queue (`docs/history_db_schema.md` "Outdated stored analyses") re-analyses old runs, so no migration is needed.

### 2. `DiagnosticCase`, `Symptom` and `case_id` are a vestigial aggregate; `runs.case_id` is never written in production
- Severity: high
- Effort to fix: M
- Area: backend (domain, analysis, recording, history), docs
- Evidence:
  - `analysis/run_analysis.py:157-160` builds `DiagnosticCase.start(car=car_from_run_metadata(metadata), symptoms=(metadata.symptom or Symptom.unspecified(),)).add_run(test_run)`.
  - `rg "diagnostic_case\."` over `vibesensor` gives one hit: `analysis/post_analysis_summary.py:93`, which reads `.case_id`. That id is `uuid4().hex` (`domain/diagnostic_case.py:54`), new on every analysis and re-analysis. `.car`, `.symptoms` and `.test_runs` of the case have no reader (`rg "\.symptoms\b|\.test_runs\b"` finds only the class itself).
  - `recording/run_projection.py` (26 lines, `car_from_run_metadata`) exists only to feed that unread `car`; its other importer is `tests/domain/test_case_metadata_factories.py`.
  - `Symptom` has no way in: `rg -i symptom apps/ui/src apps/server/vibesensor/web` finds nothing. `create_run_metadata` (`recording/run_metadata_builder.py:52-95`), the one constructor of new run metadata, has no `symptom`, `sensor_mac`, `case_id` or `wheel_circumference_m` parameter, and `rg "symptom=|sensor_mac=|wheel_circumference_m=|\.symptom ="` finds only the JSON decoder (`recording/run_metadata.py:105-110`). The four fields can only round-trip values that nothing ever sets. `RunMetadata.tire_circumference_m` (`recording/run_schema.py:278-284`) keeps a fallback branch for the never-set `wheel_circumference_m`.
  - `runs.case_id` (`history/db_schema.py:22`, documented at `docs/history_db_schema.md:49` as "Diagnostic case this run belongs to"): `HistoryDB.create_run` and `finalize_run` accept `case_id` (`history/history_db.py:271,376`), but the only production callers, `recording/persistence_writer.py:185` and `:322`, never pass it. `rg "case_id=" apps/server` shows only tests do. The column is always NULL outside tests, yet it is selected, projected (`history/db_projection.py:271,319`) and serialised (`history/records.py:100,122`).
  - `rg case_id apps/ui/src` (excluding `generated/`): no hits.
- Why it is debt: a "top-level aggregate" that spans five packages, a DB column, a docs row and six test files (`rg -l "DiagnosticCase|Symptom\b" apps/server/tests`), and models a feature (cases grouping runs, a stated complaint) that does not exist. Readers of `docs/domain-model.md:64,181` are told it is the case scope.
- Suggested remedy: remove `DiagnosticCase`, `Symptom`, `run_projection.py`, the four dead `RunMetadata` fields and the `case_id` plumbing; leave the SQLite column in place as an unused nullable column (the precedent is `whole_run_artifact_manifest_json`). If cases are planned, say so in the owner decisions instead.

### 3. A cluster of dataclass fields that are computed and stored but never read
- Severity: medium
- Effort to fix: S
- Area: backend
- Evidence (scan: every `@dataclass` field in `vibesensor/` with zero `ast.Attribute` loads and zero string-constant uses in the package, then `rg -w` per name over `vibesensor`, `tests`, `tests_e2e`, `tools`, `apps/ui/src`):
  - `analysis/location_scoring.py:42-45` `LocationAnalysisResult.corroborated_by_n_sensors`, `top_location_samples`, `second_location_samples`, `per_bin_results`: set at `:204-206` and `analysis/location_analysis.py:76` (a `replace()` that copies every per-bin result); 0 reads, 0 test hits.
  - `domain/driving_phase_summary.py:27` `phase_type_summaries`: built by a 15-line loop at `analysis/phase_segmentation.py:410-425`; 0 reads, 0 test hits.
  - `live/models.py:19` `ProcessorConfig.waveform_display_hz`: threaded from `dsp/constants.py:22 WAVEFORM_DISPLAY_HZ` ("sent to the UI waveform chart") through `app/composition.py:164` and `live/processor.py:41,50`; never read. `rg -i waveform apps/ui/src` finds no chart. Nineteen test call sites pass it.
  - `analysis/run_data_preparation.py:41-42` `PreparedRunData.start_ts`/`end_ts`: set at `:111-112`, never read.
  - `domain/finding_evidence.py:45` `Signature.observation_ids`; `domain/vehicle_configuration.py:139` `transmission_code` (set at `settings/_vehicle_configuration_rows.py:160`); `web/health_state.py:16` `db_corruption_details` (set at `:42`): 0 reads, 0 test hits.
  - `analysis/post_analysis_input.py:42` `raw_replay_window_coverages` and `domain/speed_profile.py:31-32` `idle_fraction`/`speed_unknown_fraction`: read only by tests. The debt log removed two sibling copies on `PostAnalysisRunInput` and missed this one.
  - `app/config_schema.py:95` `AppConfig.repo_dir`: `rg "\.repo_dir|repo_dir="` over `apps` and `tools` finds nothing.
  - No reflective reads: `rg "asdict\(|fields\("` shows `asdict` only on `PendingBoot` and the History owner view, and `fields()` only on `JsonContract`, `AnalysisSettingsSnapshot` and `SensorFrame`.
- Why it is debt: each field implies to the reader that some decision depends on it. Several cost real work per run (the per-bin tuple, the phase-summary loop).
- Suggested remedy: delete the fields and the code that fills them; delete `WAVEFORM_DISPLAY_HZ` and its parameter. Ruff's `ARG` does not see write-only fields, so a small AST check in `tests/hygiene` would keep them out.

### 4. Sensor names are persisted twice: `client_names` table and the settings snapshot
- Severity: medium
- Effort to fix: M
- Area: backend (ingest, history, web)
- Evidence:
  - `docs/history_db_schema.md:144-151` calls `client_names` a "Legacy compatibility table" and says the settings snapshot (`sensorsByMac`) is authoritative.
  - It is still written on every assignment: `web/clients.py:116-135` stores the location through `sensor_settings_store.assign_sensor_location`, then copies the stored name into the registry with `registry.set_name` / `clear_name`, which persists to SQLite via `ingest/client_metadata.py:68-83` and `history/history_db.py:1001-1018`.
  - It is read at start-up (`ingest/client_metadata.py:54-66`) and its remaining job is `known_client_ids` (`:136`), which lets `ingest/registry.py:669-677` list offline sensors. `settings/sensor_metadata.py:13-40` already prefers the snapshot name for display.
  - Search: `rg "client_names|set_name\b|clear_name\b"` over `apps/server/vibesensor`; the only production caller of `set_name`/`clear_name` is `web/clients.py:130,135`.
- Why it is debt: two stores for one fact, updated in sequence without a transaction, plus a table, three DB methods, a manager class with failure handling, and `tests/ingest/test_client_name_persistence_errors.py` for a store the docs already call non-authoritative.
- Suggested remedy: have the registry take known sensors and names from the sensor-settings reader it is already given (`app/composition.py:196,226`), then drop the table's read/write path and the doc section.

### 5. `docs/designs/final-report-redesign.md`: 679 lines describing a report that was never built
- Severity: medium
- Effort to fix: S
- Area: docs
- Evidence: the file's own header (`:3-7`) says "Superseded ... The report it describes ... was not built". `docs/README.md:45` lists it as "Superseded". `rg "final-report-redesign"` over the repo finds only that index row. It is the only file in `docs/designs/` and the fifth-largest doc.
- Why it is debt: it reads like a specification ("Action status", appendices A-D), is found by every repo-wide search for report terms, and competes with `docs/report_pipeline.md`. Git already keeps it.
- Suggested remedy: delete the file, the `docs/designs/` directory and the "Design records" table in `docs/README.md`.

### 6. Analysis-settings constants have three names each, and two are dead
- Severity: medium
- Effort to fix: S
- Area: backend (domain, settings)
- Evidence:
  - `domain/analysis_settings.py:10,21,30,58` define `ANALYSIS_SETTINGS_POSITIVE_REQUIRED_KEYS`, `_NON_NEGATIVE_KEYS`, `_BOUNDS`, `_DEFAULTS`.
  - `domain/analysis_settings.py:79-82` re-binds them as class variables `POSITIVE_REQUIRED_KEYS`, `NON_NEGATIVE_KEYS`, `_BOUNDS`, `DEFAULTS`.
  - `settings/analysis_settings_schema.py:22-25` re-binds the class variables back to module names identical to the domain ones (including the private `AnalysisSettingsSnapshot._BOUNDS`) and lists them in `__all__` (`:45-52`).
  - `ANALYSIS_SETTINGS_FIELDS` (`:39-43`) and `ANALYSIS_SETTINGS_AXLE_FIELDS` (`:34`) have no user: `rg "ANALYSIS_SETTINGS_(FIELDS|AXLE_FIELDS)\b" apps tools` hits only this file. Of the six exported names only `ANALYSIS_SETTINGS_NUMERIC_FIELDS` is imported elsewhere (`tests/test_support/core.py:15`).
  - The same constant is already imported under both spellings: `settings/car_config.py:26` and `tests/test_support/core.py:13` use `ANALYSIS_SETTINGS_DEFAULTS`; `recording/recorder.py:221` and `settings/car_settings.py:56` use `AnalysisSettingsSnapshot.DEFAULTS`.
- Why it is debt: this is the re-export pattern the log says was removed, hidden behind an assignment instead of an import, so the AST scan for `from M import N` re-exports did not see it.
- Suggested remedy: keep one spelling (the domain module constants), have `sanitize_analysis_settings` import them directly, delete the aliases and the two dead tuples.

### 7. Two console scripts with no caller
- Severity: low
- Effort to fix: S
- Area: backend, tooling
- Evidence:
  - `apps/server/pyproject.toml:64` `vibesensor-fw-info` -> `updates/firmware/firmware_cache.py:273 cache_info_cli`. `rg "fw-info|cache_info_cli"` over the repo finds only the entry point, the definition and `__all__`. No doc, script, unit file or test. `FirmwareCache.info()` (`:221-237` region) has no other production caller either (`rg "\.info\(\)"`: only `:285` and three tests).
  - `pyproject.toml:65` `vibesensor-release-fetch` -> `updates/releases/cli.py` (39 lines). `rg "release-fetch|fetch_latest_wheel_cli"`: only `tests/updates/test_update_tool_cli_fault_boundaries.py`. The updater itself uses `ServerReleaseFetcher` directly (`updates/runtime.py:94`).
  - `firmware_cache.py:290-291` also keeps an `if __name__ == "__main__": refresh_cache_cli()` block beside the `vibesensor-fw-refresh` entry point that `install_pi.sh:123` and the image template use.
- Why it is debt: installed commands are public surface on every Pi; each has argument parsing and error handling to keep working.
- Suggested remedy: remove both entry points, `releases/cli.py`, `cache_info_cli`, `FirmwareCache.info` and their tests, unless the owner uses them by hand over SSH; in that case add a line to the runbook.

### 8. Firmware: a tested helper that production does not call, test-only packers, a dead build flag
- Severity: low
- Effort to fix: S
- Area: firmware
- Evidence:
  - `firmware/esp/lib/reliability/reliability.h:67-77 clamp_frame_samples` is called only from `test/test_reliability_logic/test_main.cpp:17,23,31`. Production computes the same clamp inline in `src/runtime_config.h:58-64` (`kFrameSamples`). The tests therefore cover code that does not ship, and the shipped expression has no test.
  - `lib/vibesensor_proto/vibesensor_proto.cpp:231-246 pack_data_ack` and `:267-277 pack_hello_ack`: the sensor only parses ACKs. `rg -w "pack_data_ack|pack_hello_ack" firmware/esp/src` is empty; the callers are `test/test_protocol_contract` and `test/test_runtime_transport`.
  - `lib/vibesensor_proto/vibesensor_proto.h:16 kCmdIdentifyBytes`: one occurrence in `firmware/esp` (its definition).
  - `platformio.ini:23 -D VIBESENSOR_ATOM_ESP32_PICO=1`: `rg VIBESENSOR_ATOM_ESP32_PICO` finds only `platformio.ini` and `firmware/esp/README.md:258`. No source reads it.
- Why it is debt: small, but the clamp duplicate is the kind that drifts, and the dead flag suggests board-specific behaviour that is not there.
- Suggested remedy: define `kFrameSamples` with `clamp_frame_samples`, move the two ACK packers into the native test support, delete the constant and the flag.

### 9. Version and type stamps that are written but never checked
- Severity: low
- Effort to fix: S
- Area: backend (recording)
- Evidence:
  - `recording/raw_capture.py:47-49,191-193`: every raw-capture manifest gets `schema_version = 7`, `storage_type = "run-directory-v1"`, `capture_mode = "full_run"`. `rg "storage_type|capture_mode\b|\.schema_version"` over `vibesensor` finds no reader; `tests/recording/test_raw_capture_codec.py:127` shows a version-1 manifest still decodes. The comment at `:172` ("Manifests before schema v6") describes a compatibility rule that no code ties to the version number.
  - `recording/run_schema.py:37-38` `RUN_SCHEMA_VERSION = "v2-jsonl"` and `RUN_METADATA_TYPE = "run_metadata"`: written by `run_metadata_builder.py:72-73`, round-tripped by `run_metadata.py:76-77,126-127`, read by nothing (`rg "record_type|RUN_SCHEMA_VERSION"`). The value names a JSONL format that the SQLite `samples_v2` table replaced.
  - `sensor_mac` on `RunMetadata` belongs here too (see finding 2).
- Why it is debt: a version number that is bumped by hand and gates nothing gives false assurance; the next format change will rely on it.
- Suggested remedy: either reject or branch on the manifest version where it is decoded, or stop writing the three constants. Drop `record_type` and the JSONL-era `schema_version` from run metadata.

### 10. An unused dev dependency and an orphan benchmark
- Severity: low
- Effort to fix: S
- Area: tooling, tests
- Evidence:
  - `apps/server/pyproject.toml:45` `pypdfium2`: `rg -i "pypdfium|pdfium"` finds only that line and `docs/report_pipeline.md:169` (a manual "render pages to PNG" tip). No import in `vibesensor`, `tests`, `tests_e2e` or `tools`. deptry treats the `dev` extra as dev dependencies (`pyproject.toml` `[tool.deptry]`), so it does not flag it.
  - `apps/server/tests/live/benchmark_rfft_backend.py` (96 lines): not in `BACKEND_BENCHMARK_TARGETS` (`Makefile:14`), no CI job, and `rg benchmark_rfft_backend` finds only its own docstring. It compares numpy against pyFFTW, a choice already made, and imports the private `_get_rfft_plan`.
- Why it is debt: a native wheel installed on every dev machine and CI run for nothing; a file linted and type-read on every pass that no command runs.
- Suggested remedy: drop `pypdfium2` (or move the tip into a script that imports it); delete the benchmark or add it to `BACKEND_BENCHMARK_TARGETS`.

### 11. Docs that keep history the repo already has in git
- Severity: low
- Effort to fix: S
- Area: docs, backend
- Evidence:
  - `docs/user_journey_gaps.md:14-31` is an 18-line list of shipped work packages and PR numbers, against the file's own rule at `:8-10` ("Each work-package PR removes the gaps it fixes"). Two gaps and one package (WP5, data only) remain; the file says to delete it when the last gap closes.
  - `docs/history_db_schema.md:193-205` "Historical storage comparison" compares schema v4 with v5; the file states it is "not current guidance". Current schema is v15 with no migrations (`:174`).
  - `docs/history_db_schema.md:245-257` "Retired whole-run data" plus `history/history_db.py:140-141`, which deletes `whole-run-artifacts/` on every database open, and `tests/history/test_history_db_outdated_analysis.py:42-66` which keeps the behaviour alive. No end date is recorded for this one-time clean-up.
- Why it is debt: readers must separate what is true now from what used to be. The clean-up is a migration with no exit condition.
- Suggested remedy: cut the shipped list and the v4/v5 table. Ask the owner whether any Pi can still hold whole-run sidecars; if not, delete the `rmtree`, its test and the doc section.

### 12. UI leftovers
- Severity: low
- Effort to fix: S
- Area: ui
- Evidence:
  - Dead CSS rules: `.maintenance-log-anchor` (`apps/ui/src/styles/maintenance-details.css:19`) and `.internet-panel__status` (`styles/settings-transport.css:116`). `rg` for both names over `apps/` finds only the rules. Method: every class selector in `src/styles/*.css` checked against all tokens in `src/**/*.ts(x)`, `index.html` and the backend; the other 13 misses are built with template strings (`history-owner--${tone}` and similar) and are live.
  - Unreachable i18n keys: `settings.update.phase.restore` and `settings.update.phase.updating` (`src/i18n/catalogs/en.json:827-828`, same in `nl.json`). `normalizePhase` (`src/pages/update/update_model.ts:137-142`) rewrites `restore` to `restoring_hotspot` before the lookup at `:149`, and no server code emits `updating` (`rg '"updating"' apps/server/vibesensor apps/server/root-helpers`: no hits; `UpdatePhase` in `updates/models.py:45-57` has no such member). Conversely the server emits issue phase `workflow` (`updates/manager.py:93`) with no catalogue key.
  - `src/transport/live_models.ts:8` `EXPECTED_LIVE_PAYLOAD_SCHEMA_VERSION` is an alias of `EXPECTED_SCHEMA_VERSION` with one user (`src/demo.ts:2,165`).
  - `src/pages/sensors/Sensors.tsx:63-65` picks `notice_one`/`notice_many` by hand although `translate()` (`src/i18n.ts:66-70`) already resolves `<key>_one` from `count`.
- Why it is debt: small, but each is something a translator or stylesheet reader must keep in step.
- Suggested remedy: delete the two rules, the two keys in both catalogues and the alias; add a `workflow` phase label or map it.

### 13. Small backend and config remnants
- Severity: low
- Effort to fix: S
- Area: backend, infra, tests
- Evidence:
  - `recording/sensor_frame_fields.py:716-718 sensor_frames_from_mappings`: a one-line list comprehension exported in `__all__`, with 32 uses in tests and none in production (`rg -w sensor_frames_from_mappings apps/server/vibesensor`: definition and `__all__` only).
  - `apps/server/config.docker.yaml` has the same two overrides as `config.dev.yaml` (port 8000, GPS off), and its header says it "keeps rollback data in container-local storage", which no key in the file does. Both are referenced (Dockerfile, compose, Makefile preflight, tests), so this is a stale comment and a duplicate, not a dead file.
  - `apps/server/tests/hygiene/test_gitattributes_eol_policy.py:66-67,81`: after asserting the whole list, it re-asserts two members of the same list and that `"Makefile"` is in the constant defined 60 lines above. These assertions cannot fail independently.
  - `web/clients.py:111-114` calls `registry.get(...)` twice in a row for the same id.
- Why it is debt: minor reading cost each.
- Suggested remedy: move the helper to `tests/test_support`, fix the comment (or point Docker at the dev file), drop the three redundant asserts.

---

## Things I checked and found fine

- Owner decisions respected and not re-raised: the `recording` -> `analysis` cycle, text speed bands, `scipy` and `websockets` as runtime dependencies, the four unreferenced report i18n keys.
- Backend symbols: an AST scan of every function, class and module constant in `vibesensor/` against all tracked text files (with `__all__` mentions discounted) found only FastAPI route functions, Pydantic validators and the items above. `root_side_manifest` is test-only by design (it guards `ROOT_SIDE_DIGEST`).
- Runtime dependencies: every entry in `pyproject.toml` `dependencies` has a production import. `httpx2`, `pytest-httpx`, `hypothesis`, `pypdf` and `pytest-benchmark` are used by tests or Make targets.
- UI dependencies: `preact`, `@preact/signals` and `valibot` are imported; knip is configured for files, dependencies and exports. I could not run it (no `node_modules`).
- UI i18n: `en.json` and `nl.json` have the same 1041 keys. All but the two in finding 12 are referenced literally or through a template prefix whose suffix values exist in code.
- Config keys: all six sections of `DEFAULT_CONFIG` are read by `composition.py`, `serve.py`, `bootstrap.py` or `preflight.py`.
- Make targets and `tools/`: every target is documented or used by CI; every script under `tools/` is referenced by the Makefile, CI, PlatformIO or docs. `tools/dev/physical_fault_tally.py` and `characterize_aliasing.py` are docs-only references, which I accepted as intentional.
- Tests: of 2,356 test functions only 4 have no assertion, and all four are legitimate "does not raise" checks. The hygiene tests mostly execute the real shell scripts instead of matching their text.
- Docs: a line-level duplicate scan across all Markdown found five shared long lines (server README and runbooks). The six `AGENTS.md` files and seven instruction files are short pointers, not copies.
- `artifacts/` holds only `.gitkeep`.
- Firmware constants and `VIBESENSOR_*` tunables in `runtime_config.h`: all used except those in finding 8. The `esp32-c3-devkitm-1` environment is a documented compile-only target.
- Not assessed in depth: the car-library validator's "legacy grouped row" flow (`tools/car_library/car_library_validation/_legacy.py`), the raw-capture "legacy timeline" fallback (`recording/raw_capture_timeline.py:383`), and the `infra/pi-image` shell libraries. Each may hide compatibility paths, but proving them unreachable needs fleet knowledge or history this checkout does not have.
