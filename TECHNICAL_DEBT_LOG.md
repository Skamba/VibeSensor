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
    suite went from 4439 to 4349 backend and 284 to 274 UI tests, coverage
    from 94.1% to 94.2%.
- Second test-quality pass, over the areas the first did not cover:
  - UI smoke journeys: settings screens sent update-status and health calls
    through the dev proxy to whatever backend was running. An `/api` call no
    stub answers now fails the journey, and default stubs follow the server
    contracts (several answered `{}` for required fields, and history
    insights got the run list). 77 journeys became 73: four in the critical
    file repeated page journeys, which now carry their extra checks.
  - Process-backed e2e: a run that ended in error was polled until pytest's
    timeout killed the test without its state; waits now stop at either end
    state. Simulator runs left the shared server's speed source changed for
    whichever test came next; restore fixtures put it and the language back.
    A failed readiness simulator and an over-long browser journey's process
    group are no longer lost. 27 tests became 23 (pure-API checks the unit
    suite covers were folded into journeys or removed).
  - Integration and shared helpers: asserts in `test_support` were not
    rewritten, so an empty helper failure made the diagnosis matrix raise
    IndexError instead of counting one failed seed; `wait_until` reported a
    timeout for a condition met during its last sleep. Integration tests
    now assert exact backpressure counts and reload through the real
    projection path; unused or misleading helpers were removed.
  - Verified with `make ci`, `make coverage`, `make test-e2e` (23 passed),
    `make test-e2e-browser`, the smoke journeys (73 passed, no proxy errors)
    and `make test-diagnostic-matrix` on the final code.
- Verified with `make ci` (4439 backend and 284 UI tests, `shell-lint`
  included), `make coverage` (94.1%), `make test-e2e` (27 passed),
  `make test-e2e-browser`, `make release-smoke`, the UI smoke journeys
  (77 passed), the diagnosis accuracy benchmark and
  `make test-diagnostic-matrix` (222 passed), all on the final code. The keep-awake smoke journey
  had passed only in browsers that refuse a screen wake lock; it now hides
  the Wake Lock API to exercise the video path everywhere.

### Review loop round 1

- Settings, speed sources, supervision and power (each fix has a regression
  test that failed first):
  - A non-critical task that kept failing (restarted forever) overflowed the
    restart delay's `2**n` after about 1024 restarts (some 17 h at the 60 s
    cap); the supervisor died and the task group cancelled every task, the
    processing loop included. The exponent is now capped; the logged restart
    count stays the real one.
  - gpsd resetting the connection (killed with `?WATCH` unread) ended the GPS
    task: closing the reset writer re-raised the reset from `wait_closed`.
  - An OBD connect finishing or failing after OBD was deselected left the
    status `connected` (or `disconnected` with an error) for good; the result
    is now ignored and the link hung up, as for a late poll.
  - Two speed-source updates at once (an adapter pairing, a timeout edit)
    could drop one change: each built its config before taking the settings
    lock. It is now built, saved and pushed to the live source under it.
  - A settings write failing with anything but a database, type, attribute or
    key error (an encoder refusing a value) left the change in memory but not
    on disk, and every later write failed too; any failure now restores.
  - A power-state save that failed once was never retried, so a restart forgot
    an undervoltage seen this boot.
- Tests: two OBD RTT checks and two GPS cancel checks could not fail (the
  value was known, or no speed was ever set); the config port bounds are
  tested through `load_config` (UDP ports were not) instead of the dataclass
  checks the loader preempts; order-reference helper tests moved to
  `tests/domain`, without the one the other two implied; two GPS tests named
  "ignores" for a speed they accept were renamed.
- ESP32 firmware (each fix has a native test that failed first; the
  `WiFiUdp.h` and `Esp.h` test seams now copy the pinned Arduino-ESP32 3.3.12
  behaviour, which the old seams hid):
  - One datagram longer than the receive buffer (64 bytes on the control port,
    32 on the data port) made that socket deaf until reboot: the core's
    `parsePacket()` reports nothing while unread bytes remain. A deaf control
    port meant no HELLO_ACK after the next Wi-Fi drop, so no data at all; a
    deaf data port meant no DATA_ACK, so most frames were dropped. The rest of
    a long datagram is now cleared.
  - The frame clamp allowed 240-241 samples (1462-1468 bytes), which WiFiUDP's
    1460-byte buffer sends as two datagrams the server rejects. The payload cap
    is now 1460 bytes (239 samples), enforced at compile time.
  - A frame sent once was aged from its first send, so one held over a Wi-Fi
    drop went out again at over 5 s against the 3 s bound the server assumes.
  - The fallback sensor id (MAC unreadable) reversed the MAC's byte order;
    a random fallback could be a multicast address.
  - A poll about 36-45 ms late at 800 Hz filled the FIFO and lost 1-8 samples
    that were neither counted nor resynced: a full FIFO resynced the sample
    clock only beyond 8 periods. It now resyncs beyond one period (a single
    estimate is good to about 0.4 period), so a loss of 2 or more samples is
    counted to within one, and a full FIFO that lost nothing still is not.
    `test_sampling_schedule` no longer skips the window after a stall.
  - An ADXL345 that browned out on its own (a loose cable) came back from
    power-on reset in standby: every read worked, the FIFO stayed empty, and
    the sensor stayed connected without data until reboot. A sensor with no
    sample for max(250 ms, 10 periods) since its last sample or (re)start is
    now re-initialised (`nodata` counter, error 17).
  - Bus recovery and re-init never restarted the I2C driver: the core's
    `Wire.begin()` on a started bus is a no-op. The driver now calls
    `Wire.end()` first. The `Wire.h` seam copies the core (no-op `begin()`,
    deferred `endTransmission(false)`, all-or-nothing reads); it used to
    re-init on every `begin()` and NACK inside `endTransmission(false)`.
  - Wi-Fi reused the transport's error codes 11 and 12 for a failed connect and
    a reconnect attempt; they are now 15 and 16, and `HARDENING.md` lists every
    code. Nothing on the server or in `tools/` parses them.
  - The Wi-Fi backoff counted the attempt before computing its wait, so it ran
    8 s then 10 s, not the documented 4 s, 8 s, 10 s. The wait now uses the
    count before the attempt.
  - Tests added for `service_control_rx` (a measure-only sync keeps the offset
    and is still acknowledged, identify cap, unknown command status 2, a
    foreign HELLO_ACK), the HELLO drop count, sample-clock steering onto an
    823 Hz sensor, and a slow FIFO status read not steering the clock; each
    fails under the mutation it guards. A handoff-overflow test that repeated
    `test_runtime_queue`'s `test_queue_overflow_drops_oldest_frame` was removed.
- Firmware tests: the contract fixtures now set every byte of the 32- and
  64-bit fields, int16 extremes and over-long HELLO strings (a codec dropping
  a high byte passed before); parser rejection, `service_data_rx`,
  `service_hello`, the status line, sensor retry and re-init, handoff-overflow
  gaps and sequence wrap gained tests. The reliability tests use the shipped
  constants; tests that re-implemented the re-init and Wi-Fi retry loops were
  replaced by tests of those loops (`test_runtime_sampling`,
  `test_runtime_wifi`), and a core-affinity test that repeated static_asserts
  was removed.
- Ingest, live processing and recording (each fix has a regression test that
  failed first):
  - A run's raw-capture clock proof was taken at Stop, so a sensor quiet for
    over 15 s before Stop (every run the no-data auto stop ends) or evicted
    from the registry failed it, and History replay lost its timeline. Each
    sensor now keeps the proof in force at its latest chunk; a sync that went
    stale while it streamed still fails.
  - The same no-data stop stored the run's firmware version as empty: it was
    read from the live sensors only. The run's recorded sensors now count too.
  - A raw-capture finalize finishing just as Stop gave up waiting was reported
    twice: as a timeout, and late while the run still read `recording`, so
    analysis was scheduled before the run was finalized and the metadata kept
    `timeout`. Finished and timed out are now exclusive under one lock.
  - A reboot revealed by a clock-sync ack (the sensor applied its previous
    boot's offset) restarted the session without flagging the reset, so the
    live FFT buffer kept the old boot's samples; the next frame now flushes it.
  - Ingest diagnostics kept counters for every sensor id ever seen; the
    processing tick now drops those the registry evicts (wired in
    `app/composition.py`).
  - A sensor's `last_seen_age_ms` was measured on the wall clock, so a clock
    step (NTP, the GPS time fix) showed it hours old; it now uses the
    monotonic clock, as liveness does.
- Tests: the ingest-during-compute test parks the FFT and fails if ingest
  waits for it (its 2 s threshold could not fail); the reset-flush and
  failure-message tests assert exact values; the clock proof's stale, high-RTT,
  missing-sync, missing-record and timing-guard states and the tick's DB
  timeout are tested (the guard through real frames, not an aliased copy);
  two compute tests covered elsewhere and a test restating unit constants
  were removed.
- Updater, root helpers, image build and workflows (each fix has a
  regression or static guardrail test that failed first):
  - The release workflow pasted the changelog (commit subjects, so squash-merged
    PR titles) into an unquoted heredoc in its run script: backticks or `$( )`
    there ran with the release token. The notes now go through a file
    (`--notes-file`); `tests/hygiene/test_workflow_scripts.py` allows only
    workflow-computed `${{ }}` values in run scripts (no other step
    interpolated untrusted text) and runs the changelog step on a hostile
    subject.
  - CI's `backend` path filter missed `hardware/**`, `.gitattributes` and the
    workflows the hygiene tests read, so a PR changing them skipped the tests
    that read them; `test_ci_path_filters.py` checks every `REPO_ROOT / ...`
    path the tests read against the filter.
  - An updater command that left a background child holding its output open
    could block past its timeout (the output reads were unbounded), and on a
    timeout or cancel its pipes then leaked for the server's lifetime. The
    timeout now bounds the reads, and the pipes are closed.
  - A firmware bundle of the current tag was trusted without validation, so a
    damaged one (a power cut right after activation) stayed for good; it is
    now validated and downloaded again. The new bundle is fsynced before the
    activating rename, and the cache directory after it.
  - The image's `pip wheel` / `pip install` and `install_pi.sh`'s
    `pip install -e` ignored `apps/server/constraints.txt`, so a fresh image
    could get dependency versions CI never tested.
  - The allowlist wrapper accepted a `passwd-file` of any process
    (`/proc/<any pid>/fd/N`), not only the server's as its comment said. The
    privileged helper now passes the socket peer's pid (SO_PEERCRED) as
    `VIBESENSOR_PEER_PID`, and the wrapper accepts only that pid's descriptors
    (none when stdin is not a socket).
- Tests: `tests/updates/test_privileged_commands_allowlist.py` records every
  root command the updater sends and runs each through the real wrapper (a
  wrapper missing `connection add/modify/delete/down` or `dev wifi list`
  passed before); the recovery cleanup test asserts the exact commands; a
  test that only checked an idle status was removed.
- `ROOT_SIDE_DIGEST` changed (privileged helper, allowlist wrapper,
  `install_pi.sh`): devices need the root side reinstalled for this release.
- UI (each fix has a vitest spec or smoke journey that failed first):
  - A status poll failing while Start was on its way re-enabled Start; a
    second tap sent a second start, which the server answers by ending the run
    the first one began. The Start/Stop request alone now settles `pending`.
  - A status poll sent before a guided step was marked could answer after the
    step's own response and bring the old step back; marking a step now
    refreshes the status poll, which delivers only the latest answer.
  - The `frame_loss_high` and `recent_frame_loss` readiness reasons had no
    catalog text, so the dashboard showed the raw key.
  - The update page recognised "already running" by finding `409` in the
    error text, which held only the server's detail. `apiJson` now throws an
    `ApiError` carrying `status` (its `message` is unchanged for every other
    caller), and History's download uses it too.
  - The confirmation and the add-car wizard let Tab reach the page behind
    them, and the confirmation left focus on `body` when it closed. Both are
    native `<dialog>`s opened with `showModal()` (`src/modal_dialog.ts`):
    the page behind is inert, Escape arrives as the dialog's `cancel`, and
    focus returns to the opener.
  - An older History list answering after a newer one (a reload racing a
    delete) brought the deleted run back; only the latest list now applies.
  - A list reload during a language or unit switch kept the diagnoses asked
    in the old wording: a diagnosis now records the wording it was asked in
    and is asked again when that differs.
  - English left in the UI: the nav label, the wizard's custom brand and model
    examples, and History's "not reported" queue depth.
- UI tests: `i18n.spec.ts` checks that both catalogs hold the same keys and
  placeholders; the dashboard and History stores gained store-level specs;
  the readiness test reads every reason the server can send in both
  languages through the real catalog instead of a stub `t`; the smoke
  journeys' fake WebSockets now open asynchronously from `CONNECTING` and
  refuse `send()` before `OPEN`, so the reconnect-while-connecting path runs.
- Analysis (each fix has a regression test that failed first):
  - Two unplaced sensors that were never named both advertise the firmware's
    `vibe-node` and were analysed as one sensor: one location, the report's
    sensor count 1, and their cumulative frame-loss counters interleaved in
    time, so the run read 900 dropped frames where none were lost. An
    unplaced sensor's label shared with another sensor now ends in as much of
    its id as tells them apart (`vibe-node …0001`); each location's counter
    deltas are taken sensor by sensor (two sensors at one location too).
  - The top causes were reordered into the findings' confidence order after
    selection, against the phase-adjusted ranking `docs/analysis_pipeline.md`
    and `select_top_causes` give them (a cause heard while cruising over one
    heard only while the speed changed); the selection's order now stands.
- Analysis tests: location scoring's best speed bin, corroboration and
  frequency-error weighting, the phase-adjusted top-cause ranking and
  drop-off, and the strongest speed band's point minimum had no test (each
  could be removed with the suite passing, the scoring and ranking ones with
  the accuracy benchmark passing too); now each has one that fails without
  it. The worker's retry count and a last-bin peak's strength are asserted
  exactly. `vibration_strength_db_scalar`'s `epsilon_g` (no caller) was
  removed with its vacuous test; tests restating the phase-adjusted formula
  and `Finding.with_id` were replaced by the ranking tests and a test of
  `finalize_findings`' numbering.
- History, report, web, clock and health (each fix has a regression test that
  failed first):
  - With the history DB opened write-disabled (startup `quick_check` found
    damage), a browser clock report carrying a time zone answered 500 and the
    clock was never stepped: saving the zone raised `PersistenceError`. The
    zone is now skipped with a warning and the clock is still stepped.
  - History listed only the newest 500 runs, with no paging, so older runs
    could not be opened or deleted. Every run is listed now. The list reads
    only whether a run has an analysis (`typeof`, from the row header), not
    the analysis itself: 2000 runs with large analyses list in 0.05 s instead
    of 1.0 s, without the cap. Opening a run still judges its analysis. This
    relies on the startup requeue, which now also re-queues a stored analysis
    that is not valid JSON or not an object. Before, such an analysis made
    `requeue_outdated_analyses` raise `malformed JSON` and stop startup. The
    API shape is unchanged.
  - `route_errors_to_http` passed a `ValueError` through, so pydantic and
    other validation failures came back as a text/plain 500 instead of the
    boundary's sanitized JSON 500. The only route that wanted a 4xx (OTA start
    → 400) now catches its `ValueError` inside the boundary.
  - The schema was created in autocommit (`executescript`), then
    `user_version` was set: a power cut in between left a file every later
    start rejected (`unexpected-user-tables`) and quarantined. The schema and
    its version are now one transaction.
  - A delete refusal can only be `not_found`, `active` or `analyzing`. They
    are typed now (`RunDeleteRefusal`), and the unreachable "Cannot delete run
    at this time" branch was removed with its two tests.
  - The WebSocket router's `RecursionError` handler cannot fire on CPython
    3.13: the 4096-character cap allows at most 2048 levels of nesting, which
    its json parses. It stays, because the server allows any Python from 3.13
    on and an interpreter with a smaller C stack limit raises it there; a test
    now drives that path, and another the deepest nesting under the cap.
- History, report and web tests:
  - The delete, analyzing, error and raw-capture endpoint tests now run on a
    real `HistoryDB` (`tests/web/conftest.py`), not `FakeHistoryDB`. Deleting
    an analyzing run is tested end to end; the fake's delete stubs are gone.
  - Quarantine moving the WAL files (they only exist while another process
    holds the database), and a failed move, are tested.
  - The PDF's speed chart (km/h and m/s) and felt table are rendered, and the
    felt table is in the column-fit test.
  - The `quick_check` report and log assert the exact findings. A late result
    must leave a finished run unchanged.
  - Each ignored WebSocket message asserts which guard stopped it.
  - Tests restating constants or internals were removed or folded into
    existing tests, and internal-field stripping keeps one service and one
    HTTP test.
  - `docs/history_db_schema.md` "Outdated stored analyses" now says that
    damaged analyses are re-queued too, and that the list reads only whether
    an analysis is stored.

### Review loop round 2

- UI (each fix has a vitest spec or smoke journey that failed first):
  - The Analysis tab loaded the tuning once, but the server answers it per
    active car: after switching car it showed the previous car's values, and
    Save wrote them onto the new car. A car switch now reloads it, and an
    answer for a car switched away from is dropped.
  - The add-car wizard opened from Live handed focus back to the Live button,
    hidden behind Settings by then, so focus fell to the page body. A dialog
    now returns focus to its opener only while that is shown, else to its
    fallback (Add Car).
  - A History list that failed to load said nothing and showed "Capture the
    first run from Live"; the next visit did not retry. It now shows the
    error instead of the empty state, and a visit after a failure loads again.
  - Language and speed-unit saves applied whichever answer came last, so two
    quick picks could leave the earlier one shown; the stored preferences
    loading at start could also undo a save. Only the latest save applies.
  - A failed serial-port listing on ESP Flash was an unhandled rejection with
    no message; it now shows the error.
  - A paired OBD adapter read "pairing failed" when only the reload after it
    failed; that failure is now reported on its own.
  - A rejected live payload showed the validator's English detail on the
    chart in Dutch too; the chart shows the catalog text and the detail goes
    to the log.
- UI tests: `poll()` dropping a superseded request's error and not polling on
  after a load answers while the page is hidden, the WebSocket keeping a
  quiet socket that speaks again, the reconnect backoff's 15 s cap and its
  reset after a delivery, and the shell's latest-navigation-wins rule had no
  test (each could be removed with the suite passing); each has one now.
- Backend settings, speed, clock, power and app (each fix has a test that
  failed first; each gap's test kills a mutant that survived before):
  - An ELM327 request's timeout applied to each socket read, so an adapter or
    paired GPS receiver that kept sending without the `>` prompt held the
    request as long as it talked. The timeout is now a deadline for the whole
    exchange, and a reply over 4 KiB without a prompt is a transport error.
  - The car wizard checked only that tire size and ratios were positive, and
    the server clamped a value outside `ANALYSIS_SETTINGS_BOUNDS` (a typed
    2255 mm tire became 500 mm) and saved it as user-confirmed. The car and
    analysis-settings routes now refuse such a value with a 422 naming the
    field. The bounds reach the UI as `analysisSettingsBounds`, the wizard
    shows the range under the field and blocks Finish, and its `min`/`max`
    attributes follow the bounds (aspect `min` was 20, the server's 10).
    Clamping stays only for values loaded from stored settings; no library
    value is out of range.
  - Tests added for timed-observation pruning and tolerance, time-zone
    persistence and its no-op write, `adjtimex` sync states and a failed step
    other than EPERM, run-time correction without a boot id, on a closed
    database and once per change to trusted, power-monitor boundaries
    (`issues_since`, hot hysteresis, undervoltage duration, no boot id), a
    task started after `cancel_all`, OBD RPM speed-up (six good polls, 90 %
    of the faster step), and keeping an AWD axle only while the layout stays.
  - Tests that could not fail were tightened (kernel sync state, the AWD to
    RWD axle, the GPS update age), and two lifecycle tests repeating
    supervisor tests were folded into the live-view retry test.
  - A JSON string with a lone surrogate (`"\ud800"`) in a car name, variant
    or OBD device name was refused by validation, but the 422 handler in
    `web/error_boundary.py` echoed the input and could not encode it, so the
    client got a 500. The echoed errors now escape lone surrogates; the
    request gets its 422 and nothing is stored.
- Analysis, domain and summary (each fix has a regression test that failed
  first; each gap's test kills a mutant that survived the scoped suite, and
  the split, connected-locations and felt-level mutants the accuracy
  benchmark too):
  - A near tie between two wheel corners (dominance under 1.15) gave the
    tie, the leading corner and the second corner as three findings of one
    order, filling all three top causes: the multi-corner split compared each
    corner with the tie's display text ("ambiguous location: A / B") and so
    copied the leader too. A near tie is now not split at all: its finding
    already names both corners, the only alternatives its hotspot holds, so
    a split could only repeat one of them.
  - A History projection of a stored run whose analysis selected no top
    cause reported every finding under the surfacing threshold as a top
    cause. The analysis and the projection now share one rule,
    `TestRun.effective_top_causes()` (the actionable top causes, else every
    one; a reference finding never).
  - Tests added for the second corner's own weaker finding, which locations
    count as connected throughout the run (count, mid-run gap, late join),
    a non-surfacing order adding nothing to its source's felt level,
    reloading a stored run's top causes as its own findings, the best speed
    bin when the short stretch's bin comes first, and the 0.25 surfacing
    edge. Two hotspot tests restating the weak-separation formula and the
    factory's equality with the constructor were removed.
  - A near tie's finding stores the English display text
    "ambiguous location: A / B" as its `strongest_location`, and History
    showed it as stored, in English in every language. History now names the
    tie's corners from `location_hotspot.ambiguous_locations`, translated, and
    a location the server joins with " / " (a spread-out origin) has each part
    translated. The stored text is unchanged, so stored runs read the same.
- Cross-component (UI and server contracts):
  - The hand-written UI validators were only checked to produce values that
    fit the generated contract type (`satisfies v.GenericSchema<T>`), so a
    validator could refuse a value the server sends, such as a new enum
    member. Each now also has a compile-time check that it accepts every
    contract value (`AcceptsEveryContractValue`). The update status `state`,
    `phase` and `transport` are typed as their enums in the HTTP contract,
    and the UI checks `phase` against them.
  - When the broadcaster failed to build a live payload it sent
    `{"error": "payload_build_failed"}`, which the UI rejected as a malformed
    payload ("Invalid server payload."). The frame is now in the generated
    WS types; the UI shows it as a server error that clears with the next
    valid payload.

- Updater, root helpers, image build and simulator (each fix has a test that
  failed first; each gap's test kills a mutant that survived the scoped suite):
  - The updater's ESP firmware refresh did nothing: it ran
    `python -m vibesensor.updates.firmware.firmware_cache`, which lost its
    main block in #93, so it imported the module and exited 0. Every update
    since then logged a refreshed cache, and a refresh-only update ("ESP
    firmware checked") downloaded nothing; devices kept the image's baseline
    bundle. It now calls the `vibesensor-fw-refresh` entry point with `-c`
    (the main block is back for manual runs), and a test runs the real
    command: a refresh that cannot reach its release fails.
  - The simulator's server auto-start ran `python -m vibesensor.app`, a
    package without `__main__`, so it exited 1 at once. It now runs the
    `vibesensor-server` entry point, and a test runs that command.
  - `tests/hygiene/test_module_entry_points.py` checks every
    `-m vibesensor...` run in the code, units, scripts, image build, Makefile
    and workflows has a main block (or `__main__`).
  - Tests added: the update allowlist refuses each allowed command used
    otherwise (python3 with other code, systemctl or systemd-run on another
    verb or unit, `nmcli connection export/import/reload`, other `dev wifi`
    and `device` verbs); the privileged helper refuses a NUL in an argument,
    keeps only the last 64 Ki characters of each stream, does not pass on a
    caller pid from its own environment, and knows a caller only on a Unix
    socket; the firmware cache directory is flushed after activation; a
    wheelhouse with a link, a directory or a hidden `.whl` is refused.
  - The image test that `constraints.txt` reaches the chroot only checked
    that `stage_assembly.sh` never mentions it; it now runs
    `sync_stage_repo_snapshot` and checks what the snapshot carries (rsync
    where installed: CI's backend tests install it; a stand-in for its
    exclude rules elsewhere).
  - The allowlist test listing allowed commands repeated
    `test_every_root_command_the_updater_sends_passes_the_allowlist`, which
    records them from the updater; only the connect without `--wait` it does
    not send stays. No root-side file changed: `ROOT_SIDE_DIGEST` is unchanged.

- History, report and web (each fix has a regression test that failed first;
  each gap's test kills a mutant that survived the scoped suite):
  - The server could not start on a history DB that fails `quick_check`,
    the state meant to stay readable with writes disabled: startup's
    re-queue of outdated analyses writes, so `build_runtime` raised and the
    service crash-looped. Startup now re-queues and re-analyses nothing on a
    write-disabled DB, and `list_runs()` there checks each analysis with
    `_UNUSABLE_ANALYSIS_SQL` and lists an unusable one as `analysis_corrupt`
    (elsewhere it still reads only `typeof`). A test starts `build_runtime`
    on a real damaged DB.
  - After an analysis schema bump startup re-analysed at most 1000 runs
    (`stale_analyzing_run_ids` had `LIMIT 1000`); the rest stayed
    `analyzing` (not deletable, insights 202) until the next restart. The
    limit is gone.
  - Tests added: the PDF cache key's time zone (a zone change renders
    again), a re-analysed run's PDF rendered again, `analysis_completed_at`
    cleared on re-queue, an oversized PDF not cached, and an export over
    more than one read batch and stream chunk whose spools must stay next
    to the database (the system temp directory is missing in the test).
  - The web history tests and the history service tests ran on two fake
    `HistoryDB`s; they now use a real one, and both fakes are gone.

- Ingest, recording and live (each fix has a regression test that failed
  first; each gap's test kills a mutant that survived the scoped suite):
  - A sensor restart after more than 1000 frames left `last_seq` on the old
    session's number (it only moved forward), so up to 1000 of the new
    session's frames each read as another restart: clock sync forgotten and
    stream reset on every frame. Every accepted frame now sets `last_seq`.
  - The periodic clock sync broadcast ran in a worker thread
    (`anyio.to_thread`), sending on the asyncio transport, which is not
    thread-safe, and racing the ACK handled on the loop: an ACK arriving
    before `mark_sync_sent` was dropped as unmatched. It now runs on the
    event loop, like every other control send.
  - The raw-capture clock proof called a sync acknowledged after the proof
    read the clock (the loop handling an ACK while a finalize thread takes
    the proof) `stale_sync`. That sync is the freshest; the check is gone.
  - Tests added: a buffer back after a gap longer than itself, a slow
    exchange slewed within its half round trip, stamps ahead of arrival, a
    reboot seconds after the last frame, the 5 ms synced band, the 8-step
    device-timeline window, an estimate jump before any offset applied, a
    restarted sender's timing verdict, an offset with no measured round trip,
    clock sync after a stalled tick, a stopped run's late chunks and
    checkpoints, the 20 held chunks of a sensor with no rate, and which
    finalize states take a late result.
  - The pre-sync frame test in `test_udp_data_rx.py` checked only counts on
    a fake registry; it now runs a real `SensorRegistry` through
    `complete_clock_sync` and asserts the exact timestamps each side gets.
  - `docs/time_alignment.md` described an 8-byte sync command and an offset
    computed on the sensor; it now describes the 33-byte command, the raw
    device times in the ACK and the offset the server measures and applies.
  - Two mutants survive as equivalent: clearing the dedup window on a
    firmware change (a short restart or reboot already clears it before the
    duplicate check; otherwise the frame is dropped either way) and the
    proof of a held chunk (overwritten by the next chunk's once the rate is
    known; it differs only for a sensor that stored no chunk).

### Review loop round 3

- UI, firmware, Pi image and workflows (each fix has a test that failed
  first; each gap's test kills a mutant that survived before):
  - The Pi image build synced the UI bundle into the wheel without the UI
    build record (`static/.vibesensor-ui-build.json`) that only
    `tools/build_ui_static.py` wrote, so every freshly flashed device showed
    "Asset verification: Mismatch" until its first update. `build_ui_bundle`
    now writes the record with `build_ui_static.py --record-only`, and image
    validation checks it against the packaged assets (`--verify`) and that
    the installed app finds both.
  - The health card on Settings showed most server codes raw: degradation
    reasons such as `analyzing_runs_present`, every subsystem reason code,
    the processing state and English subsystem names, in Dutch too. `make
    sync-contracts` now writes every code `evaluate_health` can send to
    `apps/ui/src/generated/health_codes.ts` (by running it with every
    condition active), and a test fails for a code without English and Dutch
    catalog text.
  - Starting a run asked for a Screen Wake Lock twice in one tick (the tap,
    then the keep-screen-on effect), and stop released only the second lock,
    so on https or localhost the screen never locked again. A request in
    flight now blocks a second one.
  - A maintenance status the boundary validators refused showed their
    English detail ("Invalid update status response: /state ...") in the
    banner in Dutch too. The banner shows catalog text and the detail goes
    to the log, as for live payloads.
  - The weekly Pi image published `main` as it was, with no check that CI
    passed on it. It now requires a successful CI push run for the commit
    before replacing the release, through the same composite action
    (`.github/actions/require-green-ci`) the server release uses.
  - The firmware acknowledged DATA frames from a DATA_ACK on the control
    socket, which the server never sends there. That branch is gone; such a
    packet now counts as an invalid control packet.
- Tests:
  - The smoke journeys did not fail on an uncaught error, an unhandled
    rejection or an app console error (a journey passed with all three
    injected). The shared fixture now fails on them; it ignores only the
    browser's log line for an error status a journey stubs and Vite's dev
    client failing to forward a console message past a fake WebSocket.
  - The health validation spec built its payload by hand without `ingest`,
    so it was invalid, and nothing checked that a valid one is accepted. It
    uses the shared `createHealthyUpdateStatus()` and has that check now.
  - New tests: the firmware holding DATA after a Wi-Fi drop shorter than the
    HELLO interval until the next HELLO_ACK, the Update form following a
    running job's transport, the SSID prefilled once (a cleared field stays
    empty), the History PDF double-click guard, the health badge turning bad
    on a write error, and a deep link opening its tab at the top.
  - `Poll.stop()` was called only by tests; it is gone, and the poll tests
    end by deactivating their poll.
- Backend (each fix has a regression test that failed first; each gap's
  test kills a mutant that survived before):
  - On a history DB that failed its startup quick_check (writes disabled), a
    recording still wrote its raw capture. With no run row or manifest,
    nothing (analysis, export, pruning, run deletion) found those files
    again, so each such recording used disk space for good. The raw-capture
    writer is now created without the DB there, `HistoryDB` refuses
    raw-capture appends, and finalizing deletes the run's capture folder. No
    startup sweep of `raw-runs/` folders without a run row was added: none
    arise now, and the runbook's recovery moves `raw-runs/` aside with the
    database.
  - One run's unexpected post-analysis exception stopped the worker and
    cleared its queue, so every run queued behind it stayed `analyzing` (not
    deletable, insights 202) until a restart. The worker now fails only that
    run and goes on. A raw data file of no whole samples raised ValueError on
    load and counted as such a bug; `append_chunk` could leave one behind
    because it ignored a short unbuffered write on a full disk. That run is
    now analysed without its raw capture, as with an unreadable manifest, and
    `append_chunk` writes the rest of a short write or cuts both files back
    to where the chunk began.
  - The update boot check reverted any update on a device whose history DB
    had already failed quick_check: the smoke test passed on its fresh DB,
    then the new slot reported the corruption and was killed and reverted at
    the deadline, though the previous version opens the same file. The
    installing release now records `db_corrupt_before` in
    `boot-pending.json` (the launcher is that release's copy, so writer and
    reader agree), and corruption reverts only when it is new. Updates
    started from earlier releases keep the old rule.
    `docs/operational-runbooks.md` gained a recovery section for a corrupt
    history DB. `boot_check.py` is outside the root side, so
    `ROOT_SIDE_DIGEST` is unchanged.
  - `vibesensor-report` rendered in km/h and the run's own offset whatever
    the user had set, crashed with a KeyError on an analysis without a
    diagnosis, and with a traceback on a file that is not a history DB. It
    now uses the stored time zone and speed unit, refuses such a run as
    History does (shared `require_report_analysis`), and reports an
    unreadable file. It still opens the DB read-write: `HistoryDB` has no
    read-only mode (its open applies the schema in a write transaction and
    runs quick_check).
  - `SignalProcessor.latest_spectra`, which live order hearing reads every
    tick, never ran in the suite; a test with a real processor now covers
    it. The same-origin guard's port comparison had no test, nor did the
    post-analysis paths where storing the error also fails, or the
    persistence writer's late metadata updates (raw-capture outcome,
    finalization stages); each now has a test that kills a mutant that
    survived before. `ReportPdfCacheKey`'s docstring named three of its five
    fields.

### Review loop round 4

- UI and workflows (each fix has a test that failed first; each gap's test
  kills a mutant that survived before):
  - System Update disabled Start on a degraded device (a degraded
    `/api/health` status, a write error, a startup error or a corrupt history
    DB), though the server accepts the update and the runbooks describe
    updating such a device. Start now stays enabled and the start checklist
    shows a "Background services" warning in the UI language; only the
    transport, the hotspot SSID, a usable USB uplink and an update already
    running block it. The spec that asserted the block now asserts the
    warning.
  - A failed analysis settings or speed source load kept the whole Settings
    view closed, so Update and ESP Flash were out of reach when a device
    needed them most. Both loaders now settle: Settings opens, and the
    Analysis or Speed tab shows the failure with a retry instead of a form
    that would save defaults. `navigate()` still keeps the current view when
    a loader rejects (none does now; History catches its own), so a unit test
    replaces the journey that covered it.
  - A refused Start or Stop (for example a 409 for a missing car) showed its
    reason only until the next status poll cleared it about 2 s later. A poll
    answer now clears only "unavailable".
  - The health card's data loss row was fixed English
    (`frames=..., queue=...`) with unformatted counts. It is catalog text in
    both languages with locale-formatted counts, as are the failure and
    queue counts.
  - A timeout and an unparsable answer showed English ("Request timed out.",
    "Invalid JSON response ...") in the banner in Dutch too. The timeout now
    aborts with a `TimeoutError` and an unparsable body throws
    `InvalidResponseError`; `errorMessage` maps both, and a cancel, to
    catalog text.
  - Picking English while the Dutch catalog chunk was still loading ended in
    Dutch. Only the latest `setLanguage` call applies now.
  - The ESP Flash status poll had no error handler, so a failing status left
    the last snapshot on screen with no sign of the failure. The banner now
    reports it.
  - The release built its firmware with an unpinned PlatformIO
    (`pipx install platformio`) while CI tested `platformio>=6,<7`. Both now
    install through `.github/actions/install-platformio`, which holds the
    only pin, and a hygiene test fails on a second pin or an unpinned
    install.
  - `apps/ui/README.md` did not list `src/generated/health_codes.ts` among
    the generated contracts, and the backend guidance did not say that a
    change to the health verdict's codes needs `make sync-contracts` and
    catalog text. Both do now.
- Tests:
  - Keep awake: nothing failed with the wake lock's `release` listener
    removed (a lock the browser drops while the page is hidden was never
    taken back) or with a lock that arrives after stop kept instead of
    released. Each now has a test.
  - Nothing checked that `validate_image_artifact` calls
    `assert_packaged_ui_build_record` or `assert_root_side_stamp_matches_app`;
    the hygiene suite passed with either call removed. A test now follows the
    functions bash defines from `validate_image_artifact` and fails for any
    `assert_*` check it never reaches.
  - The weekly image's green CI gate could carry a different `if` from its
    publish step, and nothing ran the gate's script. The workflow test now
    requires the gate's `if` to be absent or equal to the publish step's,
    and runs the action's script against a stub `gh` reporting 0 and 1
    successful runs.
- Backend (each fix has a test that failed first; each gap's test kills a
  mutant that survived before):
  - Raw-capture chunk rollback now cuts the data and index files back to the
    sizes the stream last wrote in full, instead of the position `tell()`
    reports, which stays past the end of a file opened for appending after a
    truncate. A second cut-short write in a row no longer leaves a partial
    sample that misaligns every later chunk of that sensor. A write that
    stores nothing fails the chunk, and a chunk whose index line is cut short
    is dropped from both files.
  - A raw-capture finalize that cannot be queued within 1 s is no longer
    abandoned with its streams open and no manifest. Stop still returns
    `enqueue_timeout` at once, a background thread queues the finalize when
    there is room, and the result arrives through the late-finalize path,
    which now replaces `enqueue_timeout` as well as `timeout` and schedules
    the analysis only after the manifest is in the run's metadata. Writer
    shutdown runs any finalize still waiting for room.
  - The boot-check health probe now treats a malformed or truncated HTTP
    answer (`http.client.HTTPException`) as unhealthy instead of crashing the
    supervisor, so a broken new release is still reverted.
  - The local mutation guard now also requires a browser's mutating request
    to name the device by an IP address, `localhost`, a `.local` name or a
    captive-portal probe host. That stops DNS rebinding, where Origin and
    Host match because the attacker's own domain points at the Pi. Clients
    that send no Origin or Referer are unaffected. Read-only GETs remain open
    to a rebound page, and a browser that reaches the Pi by another DNS name
    must use its IP address to make changes.
  - Post-analysis now reports a failed error store for a run without
    samples, or one abandoned after repeated crashes, as it already did for a
    failed analysis, so a run left `analyzing` by a locked or full database
    shows up as a write error instead of passing silently. The test that
    asserted no report now asserts it.
  - New tests pin behaviour no test covered: `db_corrupt_before` reaching the
    boot-check marker through the real composition, the recorder offering no
    raw chunks to a write-disabled database (no write-error count), and
    storing an analysis error keeping the end time the run was finalized
    with.

### Review loop round 5

- UI and contract sync (each fix has a test that failed first; the gap's
  test kills a mutant that survived before):
  - A request that never reached the server (phone off the hotspot, the Pi
    restarting) showed the browser's own English text, such as "Failed to
    fetch", in the Dutch UI too. Requests now reject with `NetworkError`,
    which `errorMessage` shows as catalog text, and the history download
    goes through the same path. A history smoke journey aborts the run list
    request to check it.
  - The live view dropped a heavy push's spectra when a light push replaced
    it before the next apply, so the chart skipped frames when Wi-Fi
    delivered pushes in bursts. The pending spectra are now kept.
  - The Speed tab's status poll loaded the speed and OBD adapter statuses
    with `Promise.all` and had no error handler, so one failed adapter
    request (the server's Bluetooth query can outlast the UI's timeout)
    froze the speed status with no sign of it. Both now settle: the speed
    status always applies, an adapter failure is flagged on the OBD card,
    and a failed speed status is marked as possibly out of date.
  - The spectrum overlay put technical English ("Failed to fetch
    dynamically imported module ...") into the Dutch chart load and frame
    prepare messages. It now shows catalog text only and logs the detail
    once.
  - Nothing tied the UI's HTTP routes and methods to the server's: renaming
    a route passed `tsc`, contract drift and every UI test. `make
    sync-contracts` now generates a `routes` interface from OpenAPI, and
    every API call names its route by one of its keys, with its path
    parameters and query names checked, so such a change fails both checks.
  - No backend test covered the route generator, and no test covered the
    spectrum store logging a frame prepare failure. Both have tests now,
    including one that the generated route keys match every path and
    method the server serves.
- Backend (each fix has a test that failed first; each gap's test kills a
  mutant that survived before):
  - An OTA update and an ESP flash could run at once. The update swaps the
    firmware bundle the flash reads, and its restart cancels a flash
    mid-write, which can leave a sensor erased. Each manager's start now
    refuses with 409 while the other runs, and a flash also while a
    successful update's scheduled restart is pending (about 2 s before this
    process ends). Composition wires the checks, and a test covers the real
    wiring.
  - ESP flash auto-detect treated a USB GPS receiver as the board and ran
    esptool erase on gpsd's port. It now skips the USB chips that
    `61-vibesensor-gps.rules` gives gpsd (`GPSD_USB_IDS`, which a hygiene
    test keeps equal to the rules file). An explicitly selected port is
    still flashed.
  - The OBD pair request allowed 45 s, while the helper's pair steps take up
    to 114 s at their timeouts, so a slow or out-of-range adapter got the
    "install the root-side helpers" message. The budget is now 120 s,
    checked by a test that runs the helper's worst case, and a helper
    timeout reads as a pairing timeout. The UI waited only 60 s for a pair
    and 10 s for an adapter status the server may take 25 s to answer; its
    OBD timeouts now outlast the server's budgets, and a hygiene test
    compares each UI timeout with the budget the real client passes.
  - Tests: the liveness watchdog's pause threshold (3 check intervals) was
    untested; mutants to 30 or 2 intervals survived. Two boundary tests kill
    both. The clock watch test relied on 100 ms and 50 ms sleeps; it now
    drives a fixed sequence of verdicts and waits on the poll count.
  - Accepted: the OBD admin helper's `allow_timeout` path is never used, so
    its rc 124 tolerance is dead code. Removing it changes
    `ROOT_SIDE_DIGEST`, and the root side is reinstalled by hand over SSH,
    so every device would need a manual reinstall for no change in
    behaviour. It goes with the next root-side change that needs a
    reinstall anyway.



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
