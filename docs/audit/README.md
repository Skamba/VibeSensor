# Technical debt audit, 2026-11-29

Five independent reviewers, each with a different personality and lens, audited
the repository at commit `4546abe` for technical debt. Each review was read-only.
Their full reports are in [`reviews/`](reviews/); this page consolidates them,
ranks the findings, and groups them into the five fix workstreams that follow.

Finding IDs are `<reviewer>-<n>`, where `n` is the finding's number in that
reviewer's report: `SRE` ([Grumpy SRE](reviews/grumpy-sre.md)), `ARC`
([Architecture Purist](reviews/architecture-purist.md)), `MIN`
([Minimalist](reviews/minimalist.md)), `TST` ([Test Skeptic](reviews/test-skeptic.md))
and `NEW` ([Newcomer](reviews/newcomer.md)).

## Conclusion

The code is in good shape at the level most audits look at. The import-layer
contract holds at runtime, there is almost no dead code left, about 4,000
backend tests pass with 93% coverage and nearly all of them assert real
behaviour, and the documented commands, API routes, DB schema and config keys
match the code. The debt sits in four places:

1. **What happens after a failure on the Pi.** One unexpected exception
   permanently stops the ingest, processing or recorder task while the process
   stays up (SRE-1). Nothing watches for a hung server or a hung sensor
   sampling task (SRE-3, SRE-7). If the history DB can't be opened, the
   service restarts forever (SRE-2). Several timeouts contradict each other
   (SRE-5, SRE-6).
2. **Facts with two owners.** These are dependencies the linter can't see. A
   sensor's name and location have two owners and three stores (ARC-2,
   MIN-4). `HistoryDB` is the app-wide database but sits in `history` (ARC-1).
   The car-reference capability rule exists in three copies (ARC-3). The
   health verdict is decided in `web/` (ARC-4).
3. **Data that is produced and never read.** About 500 lines of analysis fill
   summary sections nothing reads (MIN-1). The `DiagnosticCase` aggregate and
   the `case_id` column do nothing (MIN-2). About 20 dataclass fields are
   written but never read (MIN-3).
4. **Verification and docs at the edges.** A release can be built from a
   commit whose backend tests didn't run (TST-1). The browser never runs
   against the real server (TST-2). The ELM327 and ADXL345 hardware layers
   have no tests (TST-3, TST-4). There is no coverage gate (TST-5). Several
   docs state wrong numbers or mechanisms: severity bands (NEW-1), config
   precedence (NEW-2), and a protocol doc with no field layout (NEW-3).

## How the audit was run

| Reviewer | Personality | Lens | Findings (high / medium / low) |
|---|---|---|---|
| Grumpy SRE | Twenty years of 3am pages; cares about recoverability, not elegance | Reliability, operations, updater, root side, Pi image, firmware robustness | 11 (3 / 4 / 4) |
| Architecture Purist | Precise, fair, believes bugs are boundary violations | Package boundaries, ownership, duplication, contract drift | 14 (2 / 6 / 6) |
| Minimalist | Calm and ruthless; every line is a liability | Dead code, unused data, config, dependencies, docs | 13 (2 / 4 / 7) |
| Test Skeptic | Distrusts green dashboards | Tests, CI, coverage, release gating | 15 (0 / 8 / 7) |
| Newcomer | First week, follows the docs literally | Docs versus code, onboarding, naming | 14 (3 / 7 / 4) |

All reviewers were told to skip the "Owner decisions" in
[`TECHNICAL_DEBT_LOG.md`](../../TECHNICAL_DEBT_LOG.md) and debt the log records
as paid, and to cite `path:line` from code they opened. The coordinating agent
re-checked the highest-ranked claims against the code before writing this page
(marked "re-checked" below). The Test Skeptic ran the suites in a scratch copy:
`make test` 4,068 passed in 3 m 24 s (2 failures caused by the copy having no
git index), coverage 93%, `npm run test:unit` 282 passed, `make test-e2e` 27
passed. Not run by anyone: Playwright smoke, `pio test`, the diagnostic matrix.

## Ranked findings

Severity is the reviewer's; where two reviewers raised the same issue, both IDs
are listed.

### High

| ID | Finding | Evidence (abridged) | Status |
|---|---|---|---|
| SRE-1 | One unexpected exception permanently stops a core background task; systemd never notices | `app/background_tasks.py:125-131` returns on any non-restartable exception; only `ws-broadcast` passes `restartable_exceptions` (`app/lifecycle.py:213`); `docs/run_lifecycle.md:323-325` claims five services restart | re-checked |
| SRE-2 | An unopenable or schema-mismatched history DB causes a restart loop that writes a full backup on every attempt | `history/db_schema.py:155-172,209-219` (per-second timestamped backup); `systemd/vibesensor.service:38-39` `Restart=on-failure` | re-checked |
| SRE-3 | No liveness watchdog for the server or the Pi | `vibesensor.service` has no `WatchdogSec`; no `RuntimeWatchdogSec` in the image | re-checked |
| ARC-1 | `HistoryDB` (42 methods) is the app-wide database but lives in `history`; four lower layers depend on it through annotation-only imports | `recording/`, `settings/`, `ingest/`, `clock/` import it under `TYPE_CHECKING` and call it | re-checked |
| ARC-2, MIN-4 | A sensor's name and location have two owners and three stores; the HTTP edge chooses a status code by matching exception text | `settings/sensor_settings.py:59-110`, `ingest/registry.py:924-953`, `client_names` table; `web/clients.py:123` `400 if str(exc) == "Unknown location_code" else 409` | re-checked |
| MIN-1 | The persisted summary carries `data_quality`, `plots.peaks_table`, `record_length` and `sensor_locations_connected_throughout`, which no reader opens (~500 lines) | Only the writer (`analysis/summary_payload.py`) and contracts reference them | re-checked |
| MIN-2 | `DiagnosticCase`/`Symptom`/`case_id` do nothing: the id is random per analysis and production never writes `runs.case_id` | `domain/diagnostic_case.py:54` `uuid4().hex`; `recording/persistence_writer.py:185,322` never pass `case_id` | re-checked |
| NEW-1 | `docs/metrics.md` severity bands and hysteresis contradict the code | Doc 10/16/22/28/34 dB, no `l0`; code `dsp/strength_bands.py:29-34` 0/8/16/26/36/46; `severity_from_peak()` does not exist | re-checked |
| NEW-2 | `CONTRIBUTING.md` describes environment-variable config overrides and a gitignored `config.yaml`, neither of which exists | `CONTRIBUTING.md:152-171`; `config_loader.py` reads no env; no `.gitignore` entry | re-checked |
| NEW-3, ARC-12 | `docs/protocol.md` gives packet sizes but no field layout and omits `CMD_SYNC_CLOCK`; firmware header has unused `VS_FIELD_*` macros and unchecked port copies | `docs/protocol.md:26-38`; `protocol_wire.py:23-35`; `vibesensor_contracts.h:7-13` | |

### Medium

| ID | Finding |
|---|---|
| SRE-4 | The updater handles only its own exception family. Any other exception ends in a silent "failed" and can skip the hotspot rollback. |
| SRE-5 | The boot-check deadline (60 s) is shorter than the smoke-test timeout (90 s), and `quick_check` makes startup slower as history grows. (re-checked) |
| SRE-6 | Shutdown budgets add up to 55 s, but systemd's `TimeoutStopSec=20` kills the process first. (re-checked) |
| SRE-7 | Firmware: the task watchdog does not cover the sampling task, and two failure paths stop sampling while the sensor still sends HELLO. |
| ARC-3 | The "what can this car's references test" rule exists three times: readiness evaluator, `diagnosis.py`, and UI `capabilities.ts`. |
| ARC-4 | The system health verdict is computed in `web/health_snapshot.py`. |
| ARC-5 | Two run-suitability explanations are stored pre-translated, while every other explanation is stored as an i18n reference. |
| ARC-6 | The History insights response is assembled across three packages, with service logic in `web/`. |
| ARC-7 | Readiness and band reason codes are untyped strings on the server and hand-copied lists in the UI. |
| ARC-8 | `analysis/diagnosis.py` is 1,892 lines of verdict rules mixing six concerns. (re-checked) |
| MIN-3 | About 20 dataclass fields are computed and stored but never read. |
| MIN-5 | `docs/designs/final-report-redesign.md` is a 679-line design for a report that was never built. |
| MIN-6 | Analysis-settings constants have three names each; two tuples are dead. |
| TST-1 | The release gate trusts a path-filtered CI "success", and manual dispatch skips CI. (re-checked) |
| TST-2 | The built UI is never run against the real server; the smoke mocks have already drifted once. |
| TST-3 | `Elm327Session` (the Bluetooth OBD wire layer) has no test. (re-checked) |
| TST-4 | The ADXL345 driver is excluded from firmware native tests and replaced by a stub. |
| TST-5 | Coverage has no config, baseline or gate. (re-checked) |
| TST-6 | A committed `test.only` in a smoke spec passes lint; Playwright has no `forbidOnly`. (re-checked) |
| TST-7 | The dependency set that ships to the Pi is resolved separately from the set CI tested; there is no lock or constraints file. |
| TST-8 | The diagnosis seed matrix's path filter misses half the code it runs through. |
| NEW-4 | The state, config and runtime-file sections of `apps/server/README.md` are stale. |
| NEW-5 | `.gitignore` misses `raw-runs/`, `clock_state.json`, `power_state.json` and `history-db-backups/`. |
| NEW-6 | `CONTRIBUTING.md` points four times to a "Commands" section that doesn't exist. |
| NEW-7 | `make doctor` blames a missing `.venv` instead of the real Python version mismatch. |
| NEW-8 | `docs/domain-model.md` is built around types that don't exist (`RunMetadataSnapshot`, `HistoryRecord`). |
| NEW-9 | Port 80 silently falls back to 8000, and the docs don't say so. |
| NEW-10 | `docs/ai/repo-map.md` still describes three import contracts; the code has one layer order. |

### Low

SRE-8 (an uncancellable download thread), SRE-9 (the image can ship without
baseline sensor firmware), SRE-10 (hotspot script fragility), SRE-11 (a
non-atomic root-helper swap), ARC-9 (diagnosis rules re-derived in presentation
code), ARC-10 (vocabularies restated in HTTP models), ARC-11 (a pure domain
function in `settings` makes `dsp` depend on `settings`), ARC-13 (duplicate
`analysis_metadata` keys), ARC-14 (leftover names at wiring seams), MIN-7 (two
uncalled console scripts), MIN-8 (firmware test-only helpers and a dead build
flag), MIN-9 (version stamps nothing checks), MIN-10 (unused `pypdfium2`, an
orphan benchmark), MIN-11 (docs that repeat git history), MIN-12 (UI
leftovers), MIN-13 (small backend and config remnants), TST-9 (unspecced
lifecycle mocks), TST-10 (per-file fakes), TST-11 (the unused `long_sim` marker;
`test-full-suite` runs the same tests as `test-e2e`), TST-12 (`make ci` is a
subset of CI), TST-13 (no performance or memory gate), TST-14 (wall-clock
sleeps), TST-15 (unclosed SQLite connections), NEW-11 (the README's git-hooks
text), NEW-12 (wrong DB location in the schema doc), NEW-13 (client, sensor and
MAC naming), NEW-14 (overlapping guidance files and gaps in the index).

## Where reviewers agreed

Independent reviewers reached the same item from different directions. That
makes these the most trustworthy findings:

- The sensor-name double store: ARC-2 (ownership) and MIN-4 (a redundant table).
- The unused firmware `VS_FIELD_*` macros: ARC-12, MIN-8 and NEW-3.
- The orphan `benchmark_rfft_backend.py`: MIN-10 and TST-13.
- The stale comment in `config.docker.yaml`: MIN-13 and NEW-4.
- Silent failure and doc drift in run lifecycle: SRE-1 found that
  `docs/run_lifecycle.md` claims restarts the code doesn't do, the same kind of
  drift NEW-1 to NEW-12 found elsewhere.

## Deliberately out of scope

These are not raised as debt, or are left to the owner:

- The owner decisions in `TECHNICAL_DEBT_LOG.md`: the `recording -> analysis`
  cycle, text speed bands, `scipy`/`websockets` as runtime dependencies, and
  four unreferenced report i18n keys.
- Renaming the `logging` config section (ARC-14). It is in deployed YAML.
- Removing the one-time whole-run sidecar clean-up (MIN-11). That needs
  knowledge of what the fleet's devices still hold.
- A full rename of "client" to "sensor" (NEW-13). A glossary is the proposed
  fix.

## Fix workstreams

Findings are grouped by the code a fix is expected to touch, so the five
workstreams can run in parallel on separate branches with few merge conflicts.

| Workstream | Code touched | Findings |
|---|---|---|
| A. Runtime supervision, history DB start-up, updater | `app/`, `history/history_db.py` open path, `history/db_schema.py`, `updates/`, `web/health_*`, `systemd/vibesensor.service`, `docs/run_lifecycle.md` | SRE-1, SRE-2, SRE-3 (service watchdog), SRE-4, SRE-5, SRE-6, SRE-8, ARC-4, MIN-7, TST-9, TST-15 |
| B. Firmware, Pi image, root side, wire contract | `firmware/esp/`, `infra/pi-image/`, `apps/server/root-helpers/`, `apps/server/scripts/`, hotspot units, `tools/firmware/`, `tools/config/generate_contract_reference_doc.py`, `docs/protocol.md` | SRE-3 (hardware watchdog), SRE-7, SRE-9, SRE-10, SRE-11, ARC-12, MIN-8, NEW-3, TST-4 |
| C. Analysis and summary data model | `analysis/`, `summary/`, analysis-side `domain/`, `recording/run_*` metadata, `report/view_model.py`, `docs/analysis_pipeline.md`, `docs/domain-model.md` | MIN-1, MIN-2, MIN-3, MIN-6, MIN-9, MIN-13, ARC-3, ARC-5, ARC-8, ARC-9, ARC-11, ARC-13, NEW-8 |
| D. Sensors, settings, history/web seams, UI | `settings/`, `ingest/registry.py`, `ingest/client_metadata.py`, `HistoryDB` settings and client-name methods, `history/runs.py`, `history/projection.py`, `web/clients.py`, `web/history_services.py`, `web/models/`, `web/router.py`, `apps/ui/src/` | ARC-1, ARC-2, MIN-4, ARC-6, ARC-7, ARC-10, ARC-14 (except the config key), MIN-12, TST-6 |
| E. Docs, CI, tooling, test infrastructure | `README.md`, `CONTRIBUTING.md`, `docs/` (except files above), `.gitignore`, `Makefile`, `.github/workflows/`, `tools/dev/`, pytest and coverage config, `speed/obd` tests, simulator tests | NEW-1, NEW-2, NEW-4 to NEW-7, NEW-9 to NEW-14, MIN-5, MIN-10, MIN-11 (docs part), TST-1, TST-2, TST-3, TST-5, TST-7, TST-8, TST-10 to TST-14 |

Each workstream records what it fixed, what it skipped and why, and how it
verified the work in `docs/audit/fixes/<workstream>.md`.

## What would change this assessment

Most consequences above are inferred from code reading, not reproduced. Two
results would lower the severity of the reliability findings: a run of the
pipeline with injected faults (a bad datagram, a corrupt DB header) showing
that recovery works, or field logs showing these paths never fire.
