# Technical debt log

What was removed or moved to pay down technical debt, why, and how each change
was verified. Newest first. "make ci" means `make lint`, `make typecheck-backend`,
`make test` (backend suite without the opt-in diagnostic matrix), `make
ui-typecheck` and `make ui-test`.

## Owner decisions

- Decided on 2026-11-28; not to be raised again:
  - The `recording` -> `analysis` cycle stays. It is the one exception in
    the import-linter contract's `ignore_imports`. `RunRecorder` builds the
    `PostAnalysisWorker` and shares its `write_error` slot with it, so
    post-analysis errors show in the status API's `write_error`.
  - Speed bands stay stored as text ("80-90 km/h").
  - `scipy` and `websockets` stay runtime dependencies.
  - The four report keys no code references stay in
    `data/report_i18n.json`: `COLLECT_A_LONGER_RUN_WITH_STABLE_DRIVING_CONDITIONS`,
    `CONFIRM_CONCRETE_MECHANICAL_ISSUE_IDENTIFIED`,
    `FALSIFY_NO_ABNORMAL_PLAY_WEAR_OR_LOOSENESS` and
    `NO_ACTIONABLE_FINDINGS_WERE_GENERATED_FROM_CURRENT_DATA`. Analyses
    saved by older versions may still refer to them by key.

## 2026-12-05

### Test-suite strengthening: defects found and fixed

- Behavioural tests were added where critical paths had none, each written
  to fail first; the production cause was then fixed. Defects fixed:
  - Recording: Stop's stage-results write erased the stored end time; a raw
    chunk racing Stop reopened the finished capture; Stop during the first
    flush's run creation left the run `recording` (never analysed).
  - History: quarantining a corrupt database could prune the one just moved
    aside; re-projecting a stored analysis rewrote the origin (English-only
    explanation, title-cased locations) and read peak strengths below 0 dB
    back as 0.0; a run whose raw-capture manifest could not be read listed
    its raw capture as available while export and analysis went without it.
  - Ingest: clock sync after a server restart and before the first HELLO;
    sensors known only from bad datagrams were never evicted; a frame counter
    wrapping past 32 bits read as a sensor restart (FFT buffer flushed, clock
    sync forgotten) and defeated duplicate detection.
  - Web and settings: NaN/Infinity bodies answered 500, not 422; a malformed
    WebSocket frame closed the socket; sensor ids and MACs with spaces were
    accepted (an invalid MAC unpaired the OBD adapter); config values YAML
    spells differently than meant were accepted; per-axle tire sizes were
    clamped, not dropped. An OBD poll finishing after deselect re-showed it.
  - Live: a stop erased the fixed tones order hearing had placed; sensors at
    25-200 Hz never filled an FFT block; a rate learned by compute never
    resized the buffer.
  - Analysis: thinning a long run could keep one sensor (or each sensor for
    one stretch) when the row step was near a multiple of the sensor count;
    a speed dropout inside one moving phase (an acceleration, a braking
    spell) was always filled as cruise; an unplaced sensor named like a
    location ("front-left") was analysed as at that location, against
    `docs/user_journeys.md`. Such a sensor is now labelled by its id. A
    steady drive's one-speed band ("50 km/h") was unreadable, so a finding
    stated only by it had no reference speed. A run
    stored without location codes (the synthetic fixtures named wheels that
    way; they now set the code, as placement does) loses its wheel locations
    when analysed again.
  - Report: the PDF printed names outside Latin-1 as boxes; it now embeds
    the bundled DejaVu Sans and draws Chinese, Japanese and Korean in the
    standard Adobe CJK fonts; Hebrew and Arabic were drawn left to right with
    Arabic letters unjoined, and now read right to left, joined. The findings
    table's "Present" heading overran its column, and a long typed word
    overran any column.
  - Updates: a wall-clock step back made the finished status unloadable; a
    `server-v` tag gave an empty slot name whose cleanup removed every slot;
    the Wi-Fi password was redacted after lines were capped, leaking its start;
    a cancelled or timed-out smoke test left the release's server running
    (commands now get SIGTERM before SIGKILL); the firmware refresh ignored
    `VIBESENSOR_FIRMWARE_CACHE_DIR` and never recovered from a power cut;
    a firmware bundle segment with no file or offset, a non-numeric offset,
    a wrongly typed field or a path outside the bundle was skipped, so the
    sensor was flashed without that image. The bundle is now rejected, and
    the release gate refuses the same segments. A wheel with damaged
    compressed data or encrypted members crashed the install's wheel check
    instead of reporting it corrupt. A boot-check marker with a wrongly typed
    field crashed every start of the launcher. A release smoke test whose
    server never got ready hung until the server exited, not failing at its
    timeout (its output was read from a pipe the running server held open).
    With no ESP plugged in, flash auto-detect picked the Pi's own UART
    (`/dev/ttyAMA0`, which pyserial lists) as the sensor port. A cut-off or
    damaged firmware download escaped the refresh's error handling (a zip or
    zlib error, not a bad-bundle error), so it ended in a traceback. An
    SSID containing a backslash never matched nmcli's scan (terse mode
    escapes `\` as well as `:`), so the password check for a secured network
    was skipped. A USB connection name with `:` or `\` was shown with
    nmcli's escapes.
  - Config preflight: a storage path running through a regular file (where
    no one can create the missing directories) passed when its parent did not
    exist yet.
  - GPS: a gpsd line over 64 KiB ended the GPS task.
  - Release gate: `validate-firmware-manifest` passed a `flash.json` whose
    `generated_from` was not a string, which the Pi's typed decode refuses
    (no sensor could be flashed from that bundle).
  - Car library: a row's own `notes_ref` or `evidence_refs_ref` after its
    `setup_ref` was refused as a conflict with the setup's notes, while the
    same keys in the other order worked (no shipped shard was affected).
  - OBD: an adapter that accepted the RFCOMM link and reset it at once left
    the socket open on every reconnect try; a connection loop that crashed
    (the supervisor restarts it) left the adapter's one RFCOMM link open.
  - ESP flash: once the log passed its 2000-line cap, a polling client
    skipped lines, and a new job's log was appended to the previous one.
  - Privileged helper: a command's long non-ASCII output, JSON-escaped,
    outgrew the client's 512 KiB response limit and read as a broken helper.
  - `ROOT_SIDE_DIGEST` changed (the OBD admin helper's MAC check): devices
    need the root side reinstalled for this release.
- Found and left open, with the reason:
  - The PDF does not support Thai or the Indic scripts: their letters change
    shape and order by context, which needs a shaping engine (HarfBuzz, a
    native dependency) and a font per script. The supported scripts are in
    `docs/design_language.md`. The owner chose to keep this documented rather
    than add the dependency; a test checks such a name never breaks the report.
  - The boot launcher's fork and exec (`updates/boot_check.py` `main` and
    `_spawn_supervisor`) never count in line coverage: the launcher runs as a
    copy of the module's source installed into each slot (`python -IS`). Three
    real-process tests run that copy as systemd does; the owner accepted this
    over reshaping the launcher to be measurable.
- Also corrected: `docs/run_lifecycle.md` said a run whose history finalize
  failed is still queued for analysis; the code leaves it to the next start's
  recovery (now tested). `JsonContract`'s HTTP-schema half had no users and
  was removed. The diagnostic matrix's five-seed test ran under the 120 s
  timeout meant for one pipeline run and timed out on a loaded machine; its
  hang guard now scales with the seed count.
- Test-quality pass (six reviewers, one per area, each finding re-checked
  against the code before it was applied):
  - A persistence test built an update manager without a release fetcher and
    queried the live GitHub API, hiding the outcome behind a suppressed
    timeout. Manager helpers now default to a fetcher that fails the test,
    and the root `conftest.py` fails any test that resolves or connects
    beyond loopback (proxy variables are dropped so a loopback proxy cannot
    carry it out), even when the code under test swallows the error.
  - Assertions that could not fail were made exact: a finalize no-op whose
    two metadata payloads decoded equal, leak checks looping over an empty
    list, `>= 8` peaks that white noise also produced, finite-only dB checks
    (one hid a 135 dB reading, traced to a noiseless floor no production
    caller can send), range checks on animation and tween timings.
  - Fakes of internals were replaced by the real collaborator: FFTW plans,
    the GPS transport state, the sensor registry for duplicate packets, the
    UI preferences service for request-id audit logging. A rAF spec that
    read the real clock (flaky on a slow runner) now uses a fixed one, and
    fixed sleeps in retry and enqueue-timeout tests were removed.
  - Tests that repeated a stronger test, or only restated constants,
    dataclass defaults, mock return values or type hints, were folded into
    tables or removed; each removal names the test that covers it. The
    suite went from 4439 to 4350 backend and 284 to 274 UI tests, coverage
    from 94.1% to 94.2%.
  - Verified with `make ci`, `make coverage` and `make test-e2e` (27 passed)
    on the final code.
- Verified with `make ci` (4439 backend and 284 UI tests, `shell-lint`
  included), `make coverage` (94.1%), `make test-e2e` (27 passed),
  `make test-e2e-browser`, `make release-smoke`, the UI smoke journeys
  (77 passed), the diagnosis accuracy benchmark and
  `make test-diagnostic-matrix` (222 passed), all on the final code. The keep-awake smoke journey
  had passed only in browsers that refuse a screen wake lock; it now hides
  the Wake Lock API to exercise the video path everywhere.

## 2026-11-29

### Five-reviewer audit and six fix workstreams

- Five read-only reviews of `4546abe`, each with its own lens: reliability,
  architecture, accretion, tests and onboarding. They found 67 findings (10
  high). They were fixed in six parallel workstreams, grouped by the code each
  fix touches. The review and fix records lived under `docs/audit/` on the
  working branch and were removed before merging. This entry is what remains.
- Breaking changes, approved by the owner:
  - The config section that holds `history_db_path` and `app_log_path` is now
    `storage`, not `logging`. A config with only `logging` is refused, and the
    update smoke test loads the device's own config. A device installed from
    an older image therefore needs a `storage` section before it can update.
    `docs/operational-runbooks.md` ("Renamed `logging` config section") gives
    the steps.
  - A sensor node is called a sensor everywhere, no longer a client. Modules,
    identifiers, firmware names and docs follow; the routes are now
    `/api/sensors/...` and `/api/sensor-locations`, and the HTTP and WebSocket
    payload fields are renamed too. There are no aliases.
  - Stored names stay. The SQLite `client_id`/`client_name` columns, the
    `client_names` table, persisted JSON keys and the UDP byte layout are
    unchanged, and the new names map to them where data is saved and loaded.
    The re-runnable `tools/dev/rename_client_to_sensor.py` was removed once
    the rename was complete.
  - A bind failure on `server.port` ends the server. The silent port-80 to
    8000 fallback is gone.
  - The one-time `whole-run-artifacts/` clean-up on DB open is gone.
- Runtime and updater:
  - Every supervised task restarts with backoff. Ingest, processing and
    persistence end the process after repeated failures, so systemd restarts
    it.
  - An in-process liveness watchdog ends a hung server. It is not
    `WatchdogSec`, because an older release in the other A/B slot never sends
    the keep-alive.
  - The Pi image enables the SoC hardware watchdog (`RuntimeWatchdogSec=15s`).
  - An unopenable or other-version history DB is moved aside once (newest two
    kept). The server then starts on a fresh DB and reports
    `history_db_quarantined`, instead of restarting forever and writing a
    backup each time.
  - The health verdict lives in `health/`.
  - The updater records unexpected exceptions as an issue and rolls the
    transport back on any error.
  - A cancelled download stops at the next chunk.
  - The boot-check deadline exceeds the smoke-test timeout and grows with DB
    size.
  - Shutdown budgets fit inside `TimeoutStopSec=20`.
  - Two uncalled console scripts are gone.
  - `ResourceWarning` is an error in the suite, which exposed and fixed
    raw-capture files left open by `HistoryDB.close()`.
- Firmware, image and root side:
  - The sampling task is covered by the task watchdog.
  - The image build and image validation fail without baseline sensor firmware
    (`ALLOW_MISSING_BASELINE_FIRMWARE=1` for offline builds).
  - Hotspot provisioning no longer needs a writable `/var/log` and no longer
    rewrites its profile on every boot.
  - The root-helper directory is swapped with one
    `renameat2(RENAME_EXCHANGE)`.
  - `protocol_wire.py` declares each packet's fields once; `docs/protocol.md`
    and the firmware's port constants are generated from it.
  - A native test runs the real ADXL345 driver against a fake `TwoWire`.
  - Test-only firmware helpers and dead macros are gone.
- Analysis data model (`PERSISTED_ANALYSIS_SCHEMA_VERSION` 9 -> 10; stored
  runs are re-analysed by the existing re-queue):
  - Dropped from the stored summary, since nothing read them: `data_quality`,
    `plots.peaks_table`, `record_length` and
    `sensor_locations_connected_throughout`.
  - Also gone: `DiagnosticCase`/`Symptom`/`case_id`, about 20 write-only
    fields, unchecked version stamps and triple-named analysis-settings
    constants.
  - The capability rule is one function in `domain/capture_readiness.py`; its
    table is generated into the UI constants.
  - Two suitability explanations are stored as i18n references.
  - `analysis_metadata` is typed.
  - `analysis/diagnosis.py` is the `analysis/diagnosis/` package. Saved
    analyses of 26 benchmark drives matched before and after, apart from ids
    and dates.
- Sensors, history and web seams:
  - Sensor name and location have one owner (`SensorSettingsService`); typed
    errors pick 400 or 409. The `client_names` read and write path is gone,
    but the table stays.
  - The settings snapshot is read and written by `settings/settings_store.py`.
  - Readiness reason codes are typed end to end.
  - The History insights response is built in `report/history_insights.py`.
  - The UI API modules are split by route group.
  - A committed `test.only` fails lint, and Playwright refuses one in CI.
- Docs, CI and tooling:
  - Corrected: severity bands, config load order, the server README, DB
    location, the import-contract description, the hooks text and the doc
    index. A glossary was added.
  - `apps/server/data/` is ignored. `make doctor` reports the real Python
    mismatch.
  - A push to `main` runs every CI job. The release builds only a SHA with a
    green CI push run.
  - Coverage is gated at 92%.
  - `apps/server/constraints.txt` pins the dependencies that CI and the Pi
    wheelhouse share.
  - The ELM327 session is tested over a socket pair.
  - One browser journey drives the built UI against the real server (`make
    test-e2e-browser`, part of the new `make ci-full`).
  - The 30-minute benchmark runs weekly with time and memory ceilings.
  - Four wall-clock test waits wait for the event instead.
  - Removed: the superseded report design, `pypdfium2`, an orphan benchmark,
    the `long_sim` marker and `test-full-suite`.
- Left open:
  - ARC-1 in part: `recording` and `clock` still reach `HistoryDB`, so moving
    the store below them remains.
  - The UI half of ARC-9: `history_model.ts` still decides harmonics and
    secondary candidates.
  - Moving the verdict rules onto `Finding`/`TestRun`.
  - An ARM CI job for the wheelhouse.
  - mypy over tests.
  - Consolidating the remaining registry and processor fakes.
  - De-duplicating the validation recipes across the guidance files.
- Verified on the final merged tree:
  - `make lint`, `make typecheck-backend`, `make sync-contracts` (no diff),
    the UI type check and 282 UI tests pass; `make coverage` passed 4151
    backend tests at 92.95% coverage (floor 92%); `make test-e2e` passed 27.
  - Before merging, each workstream also ran `make test-e2e`. Per workstream:
    firmware `pio run` and `pio test -e native` passed (82 cases), and the UI
    smoke suite passed apart from the keep-awake video journey, which fails
    the same way on the starting commit.
  - Not run: a Pi image build, image validation, a real OTA update and the
    diagnostic matrix.

## 2026-11-28

### Heatmap placed by the server's location codes; one unused UI key

- History's heatmap matched location names to car-diagram positions with
  its own loose word rule (`heatmapLocationKey`), next to the server's exact
  `domain.locations.location_code_for_label`, which the PDF's car diagram
  uses. The two could disagree on an unusual name. The owner chose one rule:
  `history/projection.py` now adds a `location_code` to each
  `sensor_intensity_by_location` row of the insights response, and the UI
  places rows by it. `heatmapLocationKey` is gone. A row without a code is
  listed under the diagram by name, as before.
- The code is added to the response only. Stored analyses are unchanged;
  `LocationIntensitySummaryResponse` gains an optional `location_code`, and
  the generated UI contract follows (`make sync-contracts`).
- `dashboard.rotational.source.obd2` is removed from the en and nl UI
  catalogues. No code referred to it, and nothing stored can.
- Verified: a new endpoint test checks the codes, including that the stored
  analysis has none. The analysis summaries of the ten synthetic runs are
  byte-identical, and `make ci` passed (4070 backend tests, 282 UI tests).
- Follow-up: GitHub's UI smoke job (`npm run test:smoke`, not part of
  `make ci`) failed on two History journeys. Their mocked insights rows had
  no `location_code`, so the heatmap no longer placed them. The mocks, and the
  shared `makeLocationIntensityRow` default, now carry the code the server
  sends. The smoke suite passes locally apart from the phone dashboard
  journey, which waits for video playback the container's browser lacks. It
  fails the same way without this change and passes on GitHub.

### Two consecutive reviews with nothing substantial left

- Both reviews ran on commit `6069ec0`, with no change between them.
- Review A reran the earlier scans and added two: Python functions that are
  the same once identifiers are normalised, and UI functions that share a
  name. The near-duplicates it found differ in behaviour or data: the
  `sim_scene` presets, the `snapshot_codec` validators, the `firmware_bundle`
  lenient decoders, and the flash and update `stageState` rules, which are one
  rule applied to different inputs. Nothing was changed.
- Review B reran every scan again and matched Review A:
  - wrappers and forwarders;
  - dead private names and test-only production code;
  - modules with one importer, and single-method classes;
  - re-exports, Protocol seams, and duplicated field copies;
  - many-parameter functions and same-name functions;
  - unused `tests/test_support` helpers and UI exports unused in production;
  - docs paths and Makefile targets.

  It added a scan for UI constants defined twice. That scan found two, both
  left as they are:
  - `JSON_HEADERS` (`{"Content-Type": "application/json"}`) is a private
    one-liner in each of `api/settings.ts`, `api/logging.ts` and
    `api/clients.ts`.
  - `[[]]` is the empty chart data in both `spectrum_chart_model.ts` and
    `pages/spectrum/spectrum_renderer.ts`, under two different chart-data
    types.

  Sharing either would remove a line or two but would not take away any
  logic, layer or dependency.
- Result: neither review found a substantial change that could be made
  safely. The Open items above still need the owner's decision.

### One text-argument translation wrapper and one file hash

- A review after the unit-constant change compared functions that share a
  name across modules. `report/run_quality.py` (`_tr`) and
  `report/view_model.py` (`_Ctx.t`) each wrapped `report.i18n.tr` to turn
  their arguments into text, each through its own `_text` helper, which was
  `str(value)` in effect. `report/i18n.py` now has `tr_text`, which both use;
  the two `_text` helpers and `_tr` are gone. The same strings reach `tr`, so
  the report text is unchanged.
- `updates/releases/release_validation.py` had `_sha256_file`, a copy of
  `updates.artifact_validation.sha256_file`, a module it already imports. It
  uses that function now.
- Reviewed and left: the other same-named pairs are different functions
  (`percentile` in pure Python versus numpy, the two `_transmissibility`
  filters, `_line_half_width_hz` for peak width versus sweep width,
  `coerce_int` with different rounding), and the three other `_text` helpers
  read mapping keys or strip whitespace.
- Verified: `make ci` passed.

### Unit constants from one owner

- A review after the worker-bug change (small modules with one production
  importer, runtime dependencies, docs naming removed files) found nothing
  actionable except the `scipy`/`websockets` question under Open items. The
  next full review (all earlier scans rerun, plus unused `tests/test_support`
  helpers and constants defined twice) found the duplicates below, so it was
  not a clean pass.
- `common/units.py` already owned `KMH_TO_MPS` and `MPS_TO_KMH`, but
  `domain/order_reference.py` and `simulator/road_vibration.py` redefined
  `1.0 / 3.6`, and the simulator's GPS feed, client odometer and the report
  divided by a literal `3.6`. Standard gravity, `9.80665`, was written out in
  five simulator modules and `analysis/phase_segmentation.py`, and the ADXL345
  counts per g in three simulator modules. Gravity is now
  `common.units.STANDARD_GRAVITY_MPS2` and counts per g is
  `ingest.sensor_units.ADXL345_COUNTS_PER_G`, next to the scale it inverts.
  Every use keeps its arithmetic (`/ MPS_TO_KMH` where the code divided by
  3.6), so each value is the same float.
- The report converted km/h to the user's unit twice, in `format_speed` and
  `_Ctx.in_unit`; both now call `report.i18n.speed_in_unit`.
- Left: `simulator/wheel_kinematics.py` keeps its own `_G_MPS2 = 9.81` for
  tire load and rolling resistance. Changing it to 9.80665 would change the
  simulated wheel speeds the diagnostic tests replay.
- Verified: analysis summaries of the ten synthetic runs are byte-identical
  before and after; `make ci` passed.

### Worker-bug recording inlined into the post-analysis worker

- `analysis/post_analysis_failures.py` held `UnexpectedPostAnalysisBugRecorder`
  and its result dataclass `UnexpectedPostAnalysisBug`, used only by
  `PostAnalysisWorker._handle_unexpected_run_bug`. The worker built the
  recorder from its own history DB and error callback, called one method, and
  read one field of the result. That method now stores the error, reports it
  through the callback and logs it itself; the module is gone. The messages,
  their order and the stored error are unchanged; the log lines now come from
  the `vibesensor.analysis.post_analysis` logger.
- The test that called the recorder directly now drives the worker: an
  `after_run` that raises, with a history store whose write fails, and checks
  the worker's reported error and the callback message.
- Reviewed and left: `LiveWsPayloadProjector`, `RunTimeCorrector` and
  `ReleaseVenvInstaller` each have one public method, but hold state or
  wired collaborators.
- Verified: `make ci` passed.

### GPS retry delay read once

- After a connection error the GPS transport runner read
  `transition.sleep_before_retry` twice: once with `or 0.0` for the outage
  record, once for `asyncio.sleep` behind a `type: ignore[arg-type]`. It now
  reads it once into `delay_s` and uses it for both, so the ignore is gone.
  `on_connection_error` always sets the delay, so the sleep is unchanged.
- Reviewed and left: the other six `type: ignore`s (a Pydantic schema
  workaround, an untyped `serial` import, simulator kwargs and tuple shapes,
  blocking a scipy import); the UI's exported functions, which are all used in
  their module and unit-tested; `tools/`, whose scripts are all referenced from
  the Makefile, CI or docs; `report/view_model.py`, which is large but cohesive
  report-text code.
- Verified: `make ci` passed.

### Readiness tracker module, a test-only constructor and a dead argument

- `recording/capture_readiness.py` held only `CaptureReadinessTracker`, a
  two-method class that feeds observations to `CaptureReadinessState` and
  calls `evaluate_capture_readiness`. It moved into
  `recording/capture_readiness_evaluator.py` next to that function, and its
  `policy` parameter, which no caller passed, is gone. `docs/run_lifecycle.md`
  points at the new location.
- `PersistedAnalysis.from_json_object` had no production caller. The test
  helper `make_persisted_analysis` now builds the object, and the one test that
  called the classmethod uses the helper.
- `build_run_metadata` passed `incomplete_for_order_analysis=raw_sample_rate_hz
  is None` to `create_run_metadata` and then overwrote the field with
  `not order_reference_context_complete(metadata)`, which already requires a
  sample rate. The first value is no longer computed; stored metadata is
  unchanged.
- Verified: `make ci` passed.

### Recorder status built where it is read

- `build_run_recorder_status` in `recording/status_reporting.py` took 15
  keyword parameters and copied them, plus four values read from the
  persistence writer and the post-analysis worker, into
  `RunRecorderStatusSnapshot`. Its one caller, `RunRecorder.status()`, already
  held every value. `status()` now builds the snapshot itself; the function and
  its second copy of the field list are gone. The snapshot's fields and values
  are unchanged.
- Verified: `make ci` passed.

### One constructor for new run metadata

- New run metadata went through `build_run_metadata` ->
  `create_run_metadata` -> `RunMetadata.create` -> `RunMetadata(...)`.
  `RunMetadata.create` was a 27-parameter classmethod whose one production
  caller, `create_run_metadata`, only added the three analysis-version
  constants and normalized the UTC offset; the classmethod's other
  normalizations (`case_id`, `language`) applied to arguments that caller
  never passed. `create_run_metadata` now constructs `RunMetadata`
  directly and the classmethod is deleted (65 lines). Its two tests use
  `create_run_metadata`.
- Verified: make ci.

### Replay warnings read the replay summary

- `analysis/raw_capture_replay.py` passed 20 counts one by one to
  `_build_replay_warnings` at both of its call sites, each copied from the
  same objects that filled the `RawReplaySummary` beside it, and 13 to
  `_replay_confidence`. The warnings are now built from the summary (and the
  loss-policy assessment, for its affected-sensor count), and the
  confidence from the window, timeline and loss results it was unpacked
  from. The FFT-unavailable path no longer keeps six locals only to pass the
  same manifest counts twice. 222 lines removed, 129 added.
- Verified: the 549 tests that touch the raw replay; make ci.

### Summary rows built once

- `analysis/_view_types.py` defined three frozen dataclasses (speed
  breakdown, phase speed breakdown, peak table row) with the same fields as
  the summary TypedDicts `SpeedBreakdownRow`, `PhaseSpeedBreakdownRow` and
  `PeakTableRow`. `analysis/summary_payload.py` copied each row into its
  TypedDict field by field, and nothing else read the dataclasses. Analysis
  now builds the TypedDict rows directly, in the persisted key order; the
  module and the three converters are deleted. The order-label pass copies
  the claimed row instead of calling `dataclasses.replace`.
- Verified: the persisted summaries of the 10 synthetic runs are
  byte-identical before and after, key order included, apart from the
  wall-clock report date; make ci.

### Re-exports removed

- Despite the "import from the defining module" rule, 15 modules listed
  imported names in `__all__`, and 28 imported names in production code and
  tests went through another module (for example `DrivingPhase` through
  `phase_segmentation`, `FloatArray` and `SpectrumByAxis` through
  `live.models`, `LocationAnalysisResult` through `location_analysis`,
  `safe_filename` through `web._helpers`, two GitHub record types through the
  firmware fetcher). Every such import now names the defining module, and the
  re-exported names and the imports kept only for them are gone. The one left
  is `vibesensor.__version__`, the package's version attribute.
- The order-reference mapping went through three modules:
  `domain/_order_reference_helpers.py` defined the mapping-to-spec direction,
  re-exported the reverse direction from `domain/order_reference.py`, and
  `settings/order_reference_settings.py` re-exported all four names. The
  helpers module is merged into `domain/order_reference.py`, which now holds
  the spec and both mapping directions; `order_reference_settings.py` keeps
  only the cached `order_reference_spec_from_snapshot`.
- `summary.origin_fields.SuspectedVibrationOrigin` was an import alias of
  `summary.contracts.SuspectedVibrationOriginPayload`; its users name the
  type directly. The test that built a dict literal of that type and read it
  back is deleted.
- No linter catches a re-export through `__all__`; the scan used here is an
  AST pass over `from M import N` where `M` only imports `N`.
- Verified: make ci.

### Unused parameters and a constructor alias

- Ruff's `ARG` rules (unused arguments) found five
  parameters that nothing reads: `sample_rate_hz` of the module-level
  `dsp.fft_analysis.compute_fft_spectrum` (the method keeps it for its cache
  key), the positional `now` of `ClientRegistry.active_client_ids` and
  `evict_stale` (no caller passed it; both read `now_mono`), `repo_path` of
  `EspFlashManager`, and `unanchored_sensor_count` of
  `_build_replay_warnings` (the count still feeds the replay-confidence
  verdict; no warning ever used it). All removed with their arguments. The
  sixth finding, the FastAPI lifespan's `app`, is required by its signature.
- `VibrationOrigin.from_analysis_inputs` repeated the dataclass constructor
  field for field with the same defaults; callers construct
  `VibrationOrigin` directly. `LocationHotspot.from_analysis_inputs` stays:
  it filters and copies the alternative locations.
- Ruff `ARG` is now enabled for production code, so new unused parameters
  fail `make lint`; the lifespan argument is named `_app`. Tests are exempt,
  since their fakes keep the signatures of what they replace.
- Verified: make ci; `make lint` again after enabling `ARG`.

### GPS message readers no longer injected

- `GPSSpeedMonitor.run` passed two staticmethods, wrappers around
  `read_tpv_mode` and `read_non_negative_metric`, as `tpv_mode` and
  `read_metric` through `GPSTransportState.run`, `GPSTransportRunner.run`,
  `_read_session` and `ingest_message` to `classify_transport_message`.
  With any reader set, that called `normalize_tpv_payload`, a second TPV
  parser identical to `classify_gpsd_message`'s for the default readers,
  which are the only ones production passed. The parameters, the
  `TpvModeReader`/`MetricReader` aliases, both wrappers,
  `classify_transport_message` and `normalize_tpv_payload` are deleted;
  `ingest_message` calls `classify_gpsd_message`. The three tests that fed
  custom readers are deleted; the default parsing keeps its tests.
- Left as is: `GPSSpeedMonitor` and `GPSTransportState` expose about 25
  settable state properties that production barely writes. About 55
  assignments in the GPS status-contract tests set state through them;
  driving those tests through gpsd messages instead would trade roughly 110
  lines of passthroughs for a rewrite of those tests.
- 221 lines removed, 12 added.
- Verified: make ci.

### Test-only speed-setting chains removed

- `set_speed_override_kmh`, `set_manual_source_selected` and
  `set_fallback_settings` were defined on `SpeedResolutionPolicy` and
  forwarded through `ObdRuntimePolicy`, `ObdService`, `GPSSpeedMonitor` and
  `SpeedSourceService`: 15 methods. Production only ever calls
  `apply_speed_source_settings`, which sets all three values through the same
  normalization; the setters were reached only by tests.
  `set_fallback_settings` also accepted and ignored arbitrary `**kwargs`.
  All 15 are deleted; their tests (clamping, NaN/negative rejection, the
  500 km/h cap) now go through `apply_speed_source_settings`.
- `post_analysis_executor.PostAnalysisRunner` was a single-implementation
  Protocol whose return type also allowed a plain mapping, converted by a
  `_analyze` helper; no runner returns one. It is now a `Callable` alias
  returning `PersistedAnalysis`, and the helper is gone. The injected runner
  stays: the worker tests drive the worker through it.
- Verified: make ci.

### One speed-source settings service

- `settings/speed_source_runtime.py:SpeedSourceSettingsService` wrapped
  `PersistedSpeedSourceSettingsService` only to push each saved
  configuration into the live speed source; `SettingsServices` carried both.
  The persisted service now takes the optional live speed source and applies
  after each save and on startup sync. The wrapper module, the
  `speed_source_service` field and the persist-only
  `preview_speed_source_update`/`persist_speed_source` pair (used only by
  tests) are gone. The settings-runtime tests use the real settings services
  instead of a hand-written store fake.
- `apps/server/README.md` named three settings classes that no longer exist;
  it now names the current ones.
- Verified: make ci.

### One speed-source service instead of read and write views

- `speed/source_coordinator.py` split one service into
  `SpeedSourceObservationService` and `SpeedSourceControlService`. Both held
  the same GPS monitor and OBD service and shared the selected source
  through a separate `_SelectedSourceState` holder; a `SpeedSourceServices`
  bundle and `build_speed_source_services()` wired them together. It is now
  one `SpeedSourceService` that owns the selected source under its own lock.
  The holder, the bundle and the builder are deleted.
- Verified: make ci.

### Post-analysis input stops copying its own replay summary

- `PostAnalysisRunInput.raw_capture_available` and
  `raw_backed_summary_row_count` repeated two fields of its `raw_replay`
  summary; the second was read only by tests. Both are gone; readers use
  `run.raw_replay`. The fields copied from the loaded run stay, because the
  executor drops the loaded run (and its memory-mapped raw capture) before
  the analysis starts.
- Verified: `make lint`, `make typecheck-backend`, `make test`.

### Summary serializer reads AnalysisResult directly

- `analysis/summary_payload.py` copied about 28 `AnalysisResult` fields into
  `AnalysisSummaryBuildContext` only to hand them to
  `summary/builder.py:build_analysis_summary`, its one production caller,
  and then patched `warnings`, `report_date` and `plots` into the returned
  dict. The serializer now builds the payload from `AnalysisResult` in one
  dict; `summary/builder.py` (247 lines) is deleted. The summary package
  also no longer annotates analysis-layer types.
- The builder's direct test now goes through the production path
  (`summarize_mappings`).
- Follow-up: `summary/plots_payload.py`, whose four serializers took
  analysis-layer row types and had the same single caller, moved into
  `analysis/summary_payload.py` as private helpers. That removed the last
  `summary` -> `analysis` import, so the two packages no longer form even an
  annotation-only cycle.
- Verified: the persisted summaries of 10 synthetic runs, with key order
  kept (the earlier 8 plus a set and an empty `end_time_utc`), are
  byte-identical before and after apart from the wall-clock report date;
  make ci.

### One analysis entry point instead of a five-module context chain

- `RunAnalysis(...).summarize()` passed the run through
  `PreparedAnalysisContext` (12 fields), `FindingsBuildRequest` (12 fields
  copied from it, one never read), `FindingsBundle` and `AnalysisResult`
  (copying the context's fields again), spread over five modules. It is now
  one function, `analyze_run()` in `run_analysis.py`, which also owns
  `AnalysisResult`. `build_findings` reads `PreparedRunData` directly.
- Deleted: `_analysis_models.py`, `findings_bundle.py`,
  `prepared_analysis_context.py`, `_analysis_result_builder.py`,
  `_analysis_result.py`, the `RunAnalysis` class and the
  `build_phase_summary` wrapper.
- Computed once instead of twice: the run's speed statistics and phase
  summary are kept on `PreparedRunData`; `AnalysisResult` no longer repeats
  them, nor `reference_complete` (read from the metadata).
  `AnalysisResult.run_suitability` is typed as always present, which it was,
  and post-analysis drops its `is not None` check.
- `docs/analysis_pipeline.md` names the new entry point and the defining
  modules of the public names (it still listed `vibesensor.analysis` as a
  re-exporting package).
- Verified: the persisted summaries of 8 synthetic runs (noise, wheel fault,
  engine order, fast rear-right fault; English and Dutch) are byte-identical
  before and after, apart from the wall-clock report date; make ci.

### Fold the recorder's private helper modules back into RunRecorder

- `recording/_recorder_runtime.py` (168 lines) and `recording/_recorder_types.py`
  (108 lines) were RunRecorder methods written as free functions taking the
  recorder and reaching into its private fields (about 25 `recorder._x`
  reads). The tick loop, tick flush, run-metadata record and shutdown report
  are now methods; `RunRecorderConfig` and `RecorderShutdownReport` live in
  `recorder.py`; three one-line helpers were inlined. Both modules are deleted.
- Dead code removed: the tick loop cleared write errors starting with
  "metrics logger tick failed: ", which nothing ever wrote; it now clears only
  its own timeout message, as before in practice.
- Tests call `RunRecorder.run(sleep=...)` and `recorder._run_metadata(...)`
  instead of the module functions; the tick-rate tests drive a real recorder
  with a replaced `flush_tick` instead of a `SimpleNamespace` stand-in.
- 20 files, 384 lines removed, 264 added.
- Verified: make ci.

### One layered import-linter contract instead of three

- Replaced the three contracts (entrypoints on top; live path off post-run
  packages; report off analysis) with one layers contract that orders every
  feature package. The two forbidden contracts follow from the order and were
  deleted. The remaining cycle is named in `ignore_imports`, so any new
  package cycle fails `make lint`.
- `recording/status_reporting.py` imports `PostAnalysisWorker` for annotations
  only.
- `make lint` no longer passes lint-imports the deprecated `--config` flag.
- Docs updated: `.github/copilot-instructions.md`,
  `.github/instructions/backend.instructions.md`, `apps/server/README.md`,
  `apps/server/AGENTS.md`.
- Verified: `lint-imports` reports 1 contract kept with 5 ignored imports;
  make ci.

### Package cycles cut (commits d1fe290, 21c794b, f626a52)

Runtime package 2-cycles went from 6 (analysis/recording, analysis/summary,
dsp/live, ingest/live, recording/summary, report/summary) to 1
(analysis/recording).

- dsp <-> live: `AxisPeak` and `OrderBandPayload` moved to the dsp modules
  that build them.
- ingest <-> live: `ClientApiRow` moved to `ingest/client_payloads.py`, which
  builds it; `udp_data_rx` annotates the injected `SignalProcessor` only.
- report <-> summary: `localize_warning_list` moved to
  `report/run_quality.py`, next to the other run-quality wording.
- analysis <-> summary: analysis hands `run_noise_baseline_db` to the summary
  builder in dB. The 60-line kwargs-only `build_analysis_summary` wrapper was
  deleted; callers pass `AnalysisSummaryBuildContext`.
- recording <-> summary: the "car settings changed" warning builder moved into
  `summary/run_context_warning.py`; `order_reference_context_complete` moved
  into its only user; `recording/run_context.py` was deleted;
  `run_suitability_codec` moved from recording to summary, since no recording
  module used it.
- Verified: make ci (4073 backend tests passed); `make sync-contracts` gave no
  change to the generated UI contracts.

## Earlier iterations (c9291f3..a52052d)

30 commits, 258 files changed, about 1,470 lines removed net across the
session. Among them: mypy `--strict` and `warn_unreachable` switched on;
`tsc` set to reject unused locals and parameters and implicit returns; a Ruff
rule against importing other modules' private names; run-metadata codec layers
collapsed into direct typed codecs; the car diagram laid out once on the
server for the PDF and History; History's workshop checks worded on the
server; alias layers, single-implementation Protocols, single-caller modules,
dict mirrors of typed records and unused UI exports removed. See
`git log c9291f3..a52052d` for the full list.
