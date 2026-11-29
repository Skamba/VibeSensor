# Architecture review: structural and design debt

Reviewer: The Architecture Purist. Read-only review; nothing in the repo was changed.

## Verdict

This is a codebase whose stated boundaries mostly hold, and I say that as someone who came looking for the opposite. I recomputed the package import graph from the AST: every runtime import obeys the one layers contract, the only upward runtime edges are the five owner-approved `recording -> analysis` entries, package `__init__.py` files are docstring-only, the UI's page-isolation and contract-sync seams are real and tested, and the wire protocol is pinned byte-for-byte between firmware and server. The remaining debt is subtler and sits exactly where the linter cannot see: dependencies that are legal only because they are annotation-only, facts with two owners (a sensor's name and location; what a car's references can test), and verdicts computed at the HTTP edge instead of by the feature that owns the data. None of it is on fire. All of it is the kind of thing that turns a one-file change into a four-file change, and two of the findings (2 and 5) have user-visible consequences that I infer but did not reproduce.

Method: AST import graph over `apps/server/vibesensor` (runtime vs `TYPE_CHECKING` edges, checked against the layer order in `apps/server/pyproject.toml`), `wc -l` and function/parameter counts for every module, then targeted reading of each suspicious edge. `lint-imports` is not installed in this environment, so the contract was checked with my own script, not the real tool. I skimmed `TECHNICAL_DEBT_LOG.md` first and have not re-raised owner decisions (the `recording -> analysis` cycle, text speed bands, `scipy`/`websockets`, the four unused report keys) or items the log records as reviewed and left (`report/view_model.py` size, the GPS state passthroughs, the many-parameter scan).

Findings are ranked by severity.

---

### 1. `HistoryDB` is the application database, but lives in `history` and is reached from five lower layers through the annotation exemption
- Severity: high
- Effort to fix: L
- Area: backend
- Evidence:
  - `apps/server/pyproject.toml:120-124` sets `exclude_type_checking_imports = true`; the layer order at `:133-147` puts `history` above `summary`, `recording`, `live`, `ingest`, `settings`, `clock`.
  - Annotation-only upward imports of `vibesensor.history.history_db.HistoryDB`: `recording/recorder.py:44`, `recording/persistence_writer.py:25`, `recording/raw_capture_writer.py:25`, `recording/status_reporting.py:18`, `settings/settings_persistence.py:28`, `settings/services.py:15`, `ingest/client_metadata.py:14`, `ingest/registry.py:32`, `clock/run_times.py:27`.
  - These are real call dependencies, not just type hints: `recording/persistence_writer.py:185,255,322,349,360` (`create_run`, `append_samples`, `finalize_run`, ...), `settings/settings_persistence.py:85,135` (`get_settings_snapshot`/`set_settings_snapshot`), `clock/run_times.py:71`, `ingest/client_metadata.py:58,73,81`.
  - In the other direction `history` imports `recording`'s data model at runtime 25 times (e.g. `history/history_db.py:56-67`), so `recording <-> history` is a cycle in everything but module loading.
  - `HistoryDB` is one class of 42 methods over 910 lines (`history/history_db.py:112-1021`) covering runs, samples, raw capture, analysis attempts, clock correction, the settings snapshot (`:984-999`) and sensor names (`:1001-1019`). Its own docstring says "runs, samples, settings, and client names" (`:1`).
  - The same pattern on the live path: `ingest/udp_data_rx.py:26-27` annotates `live.processor.SignalProcessor` and `recording.raw_capture_writer`, and calls them at `:192-216`.
- Why it is debt: the contract's comment says the order means "no package import cycle can come back" (`pyproject.toml:126-130`). That is true of imports and false of dependencies. Settings persistence, sensor naming and clock correction cannot be constructed, tested or reasoned about without the history package's class, and the linter reports nothing because the repo's own rule ("annotate collaborators with their concrete class under `TYPE_CHECKING`") routes every such edge through the exemption. A change to `HistoryDB`'s settings or client-name methods has callers in four packages that the layer diagram says cannot see it. This is a different matter from the owner-decided `recording -> analysis` cycle, which is listed and visible; this one is invisible.
- Suggested remedy: move the SQLite store to a low layer that matches what it is (a `storage`/`db` package below `settings`, holding the connection, schema, and the settings/client-name tables), leaving `history` with run queries and projections. Short of that, at least split the settings-snapshot and client-name tables out of `HistoryDB` into their own small store class so `settings` and `ingest` stop depending on the run history.

### 2. A sensor's name and location have two owners and three stores
- Severity: high
- Effort to fix: M
- Area: backend
- Evidence:
  - Owner A, persisted settings: `settings/sensor_settings.py:59-110` (`assign_sensor_location`) validates uniqueness with `LocationAssignmentValidator` and writes name plus location into the settings snapshot.
  - Owner B, the ingest registry: `ingest/registry.py:924-953` (`set_location`) runs the same validator (`ingest/registry.py:36`, a second instance of the one at `settings/sensor_settings.py:26`) against its own in-memory records, and `ingest/client_metadata.py:101-113` persists the name again in the `client_names` table (`history/history_db.py:1006-1013`).
  - `record.location_code` is assigned in exactly one place (`ingest/registry.py:952`), reached only from the HTTP route, so after a restart the registry copy is empty until someone reassigns (inference from the single write site; I did not run it).
  - Because the copies can disagree, every reader reconciles them through `settings/sensor_metadata.py:13-40` (`resolve_sensor_presentation`, "Persisted sensor settings are authoritative ... with runtime fallbacks"), and a `sensor_metadata_reader` parameter is threaded through `ingest/client_payloads.py:47,88,108`, `live/ws_payload_projection.py:55`, `recording/recorder.py:103`, `recording/recording_session.py:54`, `recording/sample_flush.py:48`, `recording/sample_builder.py:47`, `recording/run_sensor_snapshot.py:55`, `recording/capture_readiness_observation.py:72`.
  - The two-store write is orchestrated inside the HTTP handler, step by step and without a transaction: `web/clients.py:117-134` (settings write, then `registry.set_location`, then `set_name` or `clear_name`), and again for removal at `web/clients.py:163-176`. The handler picks the status code by comparing exception text: `web/clients.py:123` `status_code = 400 if str(exc) == "Unknown location_code" else 409`, against the literal raised at `settings/sensor_settings.py:65`.
- Why it is debt: one fact, two validators, three persisted or cached copies, and a reconciliation function at every read. The repo guidance asks for sensor metadata writes to stay "behind the client location-assignment handoff in `web/clients.py`", which keeps the write in one place but puts a multi-step use case in the transport edge, where the guidance elsewhere says code "translates". A failure between the steps leaves the stores disagreeing; rewording one error message silently turns a 400 into a 409.
- Suggested remedy: make `SensorSettingsService` the only owner of name and location, drop `location_code`/user names from `ClientRecord` and the `client_names` table, and have the registry snapshot join against settings in one place. Raise a typed error (`UnknownLocationError` vs a conflict error) instead of matching message text.

### 3. "What can this car's references test?" is decided in three places, none of them `domain`
- Severity: medium
- Effort to fix: M
- Area: backend, ui
- Evidence:
  - Pre-record, server: `recording/capture_readiness_evaluator.py:73-125` (`_capabilities`, `_missing_engine_ratios`) maps tire / final drive / top gear / fuel type / weak confidences to `ok`, `estimated_final_drive`, `estimated_ratios`, `hybrid_estimated`, `missing_*`.
  - Post-run, server: `analysis/diagnosis.py:501-551` (`_References.electric/hybrid/manual_speed/estimated_final_drive/estimated_top_gear`) and `analysis/diagnosis.py:1547-1565` (`_estimate_reason`) apply the same hedging rules to produce source-check reasons.
  - UI: `apps/ui/src/capabilities.ts:86-128` (`carCapabilities`, `referenceCapabilities`) re-implements the pre-record table in TypeScript; its own comment says "as the server's readiness derives it". `apps/ui/src/car_references.ts:46-48` (`isWeak`) hard-codes the members of the server's `WEAK_FIELD_CONFIDENCES` ("as in the server's source checks").
  - The vocabulary is in domain (`domain/capture_readiness.py:20-35`), the rule is not.
- Why it is debt: the car pages show a verdict the server never computed. Adding a provenance tier, or changing when a plug-in hybrid is hedged, needs matching edits in `recording`, `analysis` and `apps/ui`, with only the output type shared. The repo already has the right pattern for this (`nearTieDominanceThreshold` is generated into `apps/ui/src/constants.ts:42` from `analysis/location_scoring.py:21`); this rule simply was not given the same treatment.
- Suggested remedy: put one pure function in `domain/capture_readiness.py` taking the order-reference spec, provenance and fuel type, call it from both server sites, and return the per-car capabilities on the cars API (`order_reference_status` already travels there) so `capabilities.ts` keeps only the mark and label mapping.

### 4. The system health verdict is computed in the HTTP package
- Severity: medium
- Effort to fix: M
- Area: backend
- Evidence: `web/health_snapshot.py:36-234` is one 199-line function that decides `status` (`ok`/`warn`/`degraded`, `:158-160`), accumulates `degradation_reasons` and `has_error` over twenty-odd conditions (`:93-146`), and applies policy described in its docstring (`:46-57`): which subsystems may degrade without changing the overall status because "the updater's boot check reads it". It restates `SensorTimingGuard.degraded` (`ingest/sensor_timing.py:89-91`) as a tuple literal at `web/health_snapshot.py:134`. The mutable state it reads, `RuntimeHealthState`, is defined in `web/health_state.py` and imported upward-facing by `app/background_tasks.py:25`, `app/lifecycle.py:35`, `app/composition.py:54`.
- Why it is debt: this is classification with operational consequences (an update is rolled back on the wrong status), and the guidance is explicit that HTTP edges translate and do not own classification. It can only be exercised through a function that also assembles a ~70-key response dict, and the lifecycle package has to reach into `web` to record a startup failure.
- Suggested remedy: extract a pure `evaluate_health(...) -> (status, reasons, subsystems)` beside its inputs (an `app`-level or dedicated `health` module, with `RuntimeHealthState`), and leave `web/health_snapshot.py` to serialise the result.

### 5. Analysis bakes translated sentences into the stored summary for two checks, while everything else stores i18n references
- Severity: medium
- Effort to fix: S
- Area: backend
- Evidence: `analysis/post_analysis_summary.py:89` imports `report.i18n.tr`; `:257-267` (short-run check) and `:270-285` (sampling-stride check) call it with `run.language` and append the resulting plain string as `explanation` via `append_run_suitability_warning` (`:107-119`). Every neighbouring warning in the same function stores a reference instead (`i18n_ref(...)` at `:230-231`, `:244-249`), and the reader is built for references: `report/run_quality.py:70-74` passes the stored explanation through `resolve_i18n` with the requested language. `HistoryRunService.get_insights` documents the intended model: "Its warnings stay unlocalized: the HTTP projection words them in the requested language" (`history/runs.py:37-41`).
- Why it is debt: two persisted fields carry text in whatever language the run was analysed in, in a contract that is otherwise language-neutral. My inference (not reproduced): a History view or PDF requested in the other language shows these two explanations in the stored language. It is also the only reason `analysis` needs the report's translation function at all; the remaining `analysis -> report` import is `normalize_lang` (`analysis/run_analysis.py:43`).
- Suggested remedy: store `check.explanation_i18n_ref()` (and an `i18n_ref` for the stride warning) like the other checks, and delete `_translate_check_explanation` (`analysis/post_analysis_summary.py:390-401`). Consider moving `normalize_lang` to `common` so analysis stops importing `report`.

### 6. The History insights response is assembled across three packages, with a service layer living in `web`
- Severity: medium
- Effort to fix: M
- Area: backend
- Evidence:
  - `history/runs.py:22-63` (`HistoryRunService`): three pass-throughs plus `get_insights`.
  - `history/projection.py:77-108` (`project_history_insights`) reshapes the payload.
  - `web/history_services.py:57-142` (`ProjectedHistoryRunService`) then builds the owner page and checks from `report.view_model` (`:95-111`), re-reads metadata from the projected dict (`:112-124`), merges, localises and de-duplicates warnings (`:125-134`, `:152-173`), and round-trips the result through a Pydantic `TypeAdapter` validate-then-dump (`:136-140`). The same file builds the export ZIP (`:176-248`).
  - `_is_electric_run` (`web/history_services.py:145-149`) re-derives "electric" from the payload "as the PDF decides"; the same predicate is `report/view_model.py:646`, `analysis/diagnosis.py:531-533`, `recording/run_schema.py:231`, and `apps/ui/src/pages/history/history_model.ts:227-229`.
- Why it is debt: the cause is structural. `history` sits below `report` in the layer order, so the history feature cannot ask the report for its owner page, and the composition lands in the only package high enough to see both: the HTTP edge. The guidance says not to "rebuild payload-driven business logic in report/history/web consumers"; warning de-duplication and EV detection in `web/` are that. Anyone changing what History shows must read three modules in three packages to find where a field is added.
- Suggested remedy: give the insights assembly one owner above `report` and below `web` (the `report` package already owns `build_owner_page`, `build_history_checks` and `run_quality`; an `insights` builder there would do), have it take typed `AnalysisSummary`/`RunMetadata` rather than a projected dict, and reduce `web/history_services.py` to model validation and the streaming response.

### 7. Readiness and band "reason" codes are untyped strings on the server and hand-copied lists in the UI
- Severity: medium
- Effort to fix: S
- Area: backend, ui
- Evidence: `domain/capture_readiness.py:44` and `web/models/recording.py:23` declare `reason_key: str | None`; the evaluator writes about thirty string literals (`grep -c 'reason_key="' recording/capture_readiness_evaluator.py` gives 30, e.g. `:205`, `:285`). The generated contract therefore says `reason_key?: string | null` (`apps/ui/src/generated/http_api_contracts.ts:1241`). The UI keeps three hand-written copies of subsets: `apps/ui/src/pages/dashboard/readiness.ts:37-63` (`KNOWN_REASONS`), `apps/ui/src/pages/dashboard/dashboard_model.ts:251-257` (`SPEED_REFERENCE_PROBLEMS`) and `:834-842` (`SPEED_SETUP_REASONS`). Likewise `live/payload_types.py:72` `reason: str | None` against `apps/ui/src/pages/spectrum/spectrum_model.ts:227-231` (`MISSING_REFERENCES`). In the same domain module the capability values are proper `Literal` aliases (`domain/capture_readiness.py:20-35`), which do reach the UI as unions.
- Why it is debt: the contract-sync pipeline is excellent and this field opts out of it. Renaming or adding a reason on the server type-checks everywhere and then falls through to the UI's "anything else reads as ready" default (`readiness.ts:36`).
- Suggested remedy: declare `ReadinessReason` (and the rotational-speed reason) as `Literal` aliases in `domain`, annotate the dataclass and the Pydantic model with them, re-run `make sync-contracts`, and type the three UI sets as `ReadonlySet<ReadinessReason>` or `Record<..., readonly ReadinessReason[]>`.

### 8. `analysis/diagnosis.py` is a second 1,900-line module, and it holds the run's verdict rules
- Severity: medium
- Effort to fix: L
- Area: backend
- Evidence: 1,892 lines and 74 functions (measured); `build_diagnosis` alone is 203 lines (`analysis/diagnosis.py:190-392`), `_source_checks` 108 (`:1403-1510`). The file mixes at least six concerns that change for different reasons: reference provenance (`:501-592`), alias/alternative detection (`:594-758`), location amplitudes and floors (`:781-994`), zone and weak-reason rules (`:1256-1401`), source checks (`:1403-1600`), and chart data for the PDF (`:1807-1892`). The thresholds that decide the user-visible confidence level live here as module privates (`:100-117`, e.g. `_NARROW_SPEED_KMH`, `_MAX_WEAK_REASONS`), while the guidance says "Analysis code delegates classification/ranking to domain `Finding`" and `domain/test_run.py:83-130` owns only candidate selection.
- Why it is debt: this is the module where "what the report says" is decided, and it is the hardest file in the backend to change safely. The debt log reviewed `report/view_model.py` (2,004 lines) and left it as cohesive text-building, which I accept; `diagnosis.py` is a different case because it is decision logic, not wording. Elsewhere `recording/finalize_stages.py:46-283` (`finalize_active_run`, 238 lines, 11 parameters) and `apps/ui/src/pages/dashboard/dashboard_model.ts` (1,268 lines) have the same shape on a smaller scale.
- Suggested remedy: split along the six seams above into an `analysis/diagnosis/` package (references, alternatives, amplitudes, zone/weak reasons, source checks, charts) with `build_diagnosis` as the short orchestrator; move the verdict and weak-reason predicates that need only a `Finding`/`TestRun` onto those domain objects.

### 9. Presentation edges still carry a few diagnosis rules of their own
- Severity: low
- Effort to fix: S
- Area: backend, ui
- Evidence:
  - `report/view_model.py:1175` tests `high - low >= 10.0` to choose "present over a range" vs "present at"; the analysis rule for a narrow speed range is `_NARROW_SPEED_KMH = 10.0` (`analysis/diagnosis.py:111`, used at `:1369`). Same number, two definitions, opposite sides of the persisted contract.
  - `report/view_model.py:74,1162-1163` recomputes an amplitude ratio from two rows and compares it with its own `_DOMINANT_RATIO = 1.5`, although each row already carries `ratio_to_strongest`. The module docstring says it "never re-derives the verdict, levels, order labels, amplitudes, or zones" (`:3-6`).
  - `apps/ui/src/pages/history/history_model.ts:147` defines `NON_FAULT_SOURCES`, a copy of `domain/test_run.py:83-85` `_NON_FAULT_SOURCES`; `:587-597` (`harmonics`) and `:636-655` decide in the browser which findings are harmonics of the diagnosed fault and which are secondary candidates.
  - History renders the diagnosis twice from two models: the server-built owner page (`web/history_services.py:95`) and the UI-built `primaryFinding` (`history_model.ts:599-634`).
- Why it is debt: small, but these are precisely the "payload-driven business logic in consumers" the guidance forbids, and they are the kind of rule that drifts unnoticed because both sides keep passing their own tests.
- Suggested remedy: have analysis store the decisions (a `speed_span` kind, a `dominant` flag, a `role: harmonic | secondary | non_fault` on each finding row) and let both renderers read them.

### 10. Enumerated vocabularies are restated at the HTTP boundary instead of reusing the owner's type alias
- Severity: low
- Effort to fix: S
- Area: backend
- Evidence: run lifecycle stages are defined as aliases in `history/run_lifecycle.py:21-30` and written out again in `web/models/history.py:31-41`; artifact availability at `history/records.py:25` and `web/models/history.py:25`; raw-capture finalize status at `recording/run_schema.py:42-48` (the `Literal`), `recording/run_metadata.py:48-50` (a `frozenset` of the same five strings) and `web/models/history.py:46`.
- Why it is debt: three spellings of one closed set within the server; a new status has to be added in each or the response model rejects what the feature produced. Pydantic accepts the existing `type X = Literal[...]` aliases directly.
- Suggested remedy: import the aliases into the response models, and derive the `frozenset` in `run_metadata.py` with `typing.get_args`.

### 11. A pure domain function lives in `settings`, which makes `dsp` depend on `settings`
- Severity: low
- Effort to fix: S
- Area: backend
- Evidence: `settings/order_reference_settings.py:1-30` contains only `order_reference_spec_from_snapshot`, an `lru_cache`d function from `domain.analysis_settings.AnalysisSettingsSnapshot` to `domain.order_reference.OrderReferenceSpec`; it imports nothing from `settings`. Its users are `dsp/order_bands.py:17,194`, `live/rotational_speeds.py:17`, and four `recording` modules. It is the only `dsp -> settings` import in the package (my import-graph count: 1).
- Why it is debt: the guidance wants DSP to be pure math; the layer order has to rank `dsp` above `settings` to permit this one edge. The debt log notes this module was reduced to the single function, which is the moment it stopped belonging to `settings`.
- Suggested remedy: move the function into `domain/order_reference.py` next to `order_reference_spec_from_mapping`, then `dsp` depends only on `domain` and `common`.

### 12. Firmware contract header: dead macros, and port numbers duplicated without the parity check the wire layout enjoys
- Severity: low
- Effort to fix: S
- Area: firmware, tooling
- Evidence: `firmware/esp/include/vibesensor_contracts.h:7-9` defines `VS_FIELD_VIBRATION_STRENGTH_DB`, `VS_FIELD_STRENGTH_BUCKET`, `VS_FIELD_PEAK_HZ`; a repo-wide grep finds no use outside that file. The same header's ports (`:11-13`, 9000/9001/9010) are repeated by hand in `apps/server/vibesensor/app/config_defaults.py:23,25`, `apps/server/vibesensor/ingest/registry.py:92`, `apps/server/vibesensor/simulator/sim_sender.py:224-225`, and as a literal in generated prose at `tools/config/generate_contract_reference_doc.py:106`. The header's comment (`:3-5`) asks humans to "keep these ... aligned". I found no test or `--check` that reads the header's port values (grep of `apps/server/tests`, `tools`, `firmware/esp/test`).
- Why it is debt: message layouts are generated and checked (`tools/firmware/generate_protocol_contract_fixtures.py --check`); the ports that the same two parties must agree on are aligned by comment. `FIRMWARE_CONTROL_PORT_BASE` matters at runtime: the server predicts a sensor's control port from it (`ingest/registry.py:88-92`, `:613`).
- Suggested remedy: delete the three unused `VS_FIELD_*` macros, and emit the three port constants from the existing fixture generator (or add them to its `--check`), with the docs generator reading the Python constant instead of the literal `9010`.

### 13. The persisted `analysis_metadata` block writes each count under two names and has no typed contract
- Severity: low
- Effort to fix: S
- Area: backend
- Evidence: `analysis/post_analysis_summary.py:121-128` writes `analyzed_sample_count` and `analyzed_summary_row_count` (both `len(run.samples)`), `total_sample_count` and `total_summary_row_count`, `raw_backed_sample_count` and `raw_backed_summary_row_count`; `:213-216` does the same for the two sampling counts. Of the ten keys, a grep of `apps/server/vibesensor` and `apps/ui/src` finds a production reader only for `raw_backed_sample_count` (`summary/analysis_metadata.py:43`). The block is typed `analysis_metadata: PayloadObject` (`summary/contracts.py:231`).
- Why it is debt: a rename left half-finished and frozen into stored data; every new analysis keeps writing both spellings. The untyped bag is at odds with the guidance to prefer explicit payload contracts. I have not checked external consumers of exported JSON, so removal needs the owner's view on stored and exported runs.
- Suggested remedy: give the block a `TypedDict`, pick one spelling for new analyses, and keep the reader tolerant of the old key.

### 14. Naming residue from earlier refactors at the wiring and API seams
- Severity: low
- Effort to fix: S
- Area: backend, ui
- Evidence:
  - `web/router.py:63-68`: fields whose names contradict their types: `sensor_metadata_store: SensorSettingsService`, `speed_source_service: SpeedSourceSettingsService`, `speed_status_service: SpeedSourceService`, `obd_admin_service: ObdService`.
  - Five UI API modules import one file twice under two aliases that imply a model split that no longer exists: `apps/ui/src/api/history.ts:2-3` (`import type * as Local from "../api/types"; import type * as Transport from "./types";`), likewise `settings.ts:7-8`, `logging.ts:2-3`, `clients.ts:2-3`, `car_library.ts:2-3`.
  - `apps/ui/src/api/settings.ts:128-246` hosts speed-source, OBD, update and ESP-flash endpoints; `apps/ui/src/api/logging.ts` hosts `/api/recording/*`, typed `LoggingStatusPayload = Schema<"RecordingStatusResponse">` (`apps/ui/src/api/types.ts:45`); the server config section for the history database is still `logging` (`app/config_defaults.py:27-31`, `app/config_schema.py:62`).
- Why it is debt: none of this breaks anything, but each instance tells the reader something untrue about ownership (`Local` vs `Transport`, "logging" for recording, "store" for a service). It is cheap friction paid on every read.
- Suggested remedy: rename the `WebServices` fields to match their classes, collapse the double imports to one, and split `api/settings.ts` by route group; treat the `logging` config key as an owner decision since it is in deployed YAML.

---

## Things I checked and found fine

- **Layer contract at runtime.** My AST scan of all cross-package imports found no runtime violation of `pyproject.toml:133-147` beyond the five listed `ignore_imports`, all of which still exist (`recording/recorder.py:13-14`, `recording/guided_brake_stops.py:13`, `recording/capture_readiness_evaluator.py:7-8`). `web` does not import `analysis`; `report` does not import `analysis`; `live`, `ingest` and `dsp` import nothing post-run at runtime. (Not verified with the real `lint-imports`, which is not installed here.)
- **No re-export facades.** Every package `__init__.py` is empty or docstring-only; the `__all__` lists I sampled name locally defined symbols.
- **No `*Deps`/`*Bundle` layers.** `WebServices`, `AppRuntime` and `LifecycleRuntime` are the wiring objects the guidance explicitly sanctions; services are built by plain constructors in `app/composition.py`.
- **Protocols.** Only two real `Protocol` seams exist (`updates/firmware/esp_flash_types.py:88,94` for serial ports and the flash subprocess; `updates/transport/lifecycles.py:15,29` with Wi-Fi and USB implementations). Both meet the stated rule.
- **UI page isolation.** `apps/ui/tests/page_boundaries.spec.ts` enforces no cross-page imports, with a self-test of its own scanner; stores are small (at most six signals in any one module) and transport is a single path (`ws.ts` -> `live_transport.ts` -> `live_store.ts`).
- **Backend/UI contract sync.** One generator (`tools/config/sync_contracts.py`), committed outputs, CI diff check; `apps/ui/src/api/types.ts` is pure aliases of generated schemas; the hand-written Valibot schemas in `apps/ui/src/api/update_validators.ts:269-272` are tied to the generated types with `satisfies`.
- **Firmware/server wire protocol.** Layout constants on both sides (`firmware/esp/lib/vibesensor_proto/vibesensor_proto.h:7-17`, `ingest/protocol_wire.py`) are pinned by generated fixtures and native tests; the simulator reuses `ingest`'s packing code instead of a second encoder.
- **Configuration.** `app/config_defaults.py` is 44 lines and holds only per-deployment values; I found no `os.environ` reads outside `common/` except subprocess environment construction in `updates/`.
- **dB math and line significance.** Single owners in `dsp/vibration_strength.py` and `dsp/line_significance.py`, as the guidance requires; I found no second copy.
- **History owner page.** The PDF's page 1 and History's summary are built by the same `report.view_model.build_owner_page`, and the heatmap now uses server location codes (as the debt log records). Finding 9 is about what remains beside that, not a regression of it.
