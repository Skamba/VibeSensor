# Workstream E: docs, CI, tooling, test infrastructure

Fixes for the findings assigned to workstream E in the
[2026-11-29 audit](../README.md). Branch `worktree-agent-a052634b21d376572`,
based on `4546abe`.

## Fixed

| ID | What changed | Files |
|---|---|---|
| NEW-1 | The "Severity Bands" section states the six bands from `BANDS` (`l0` 0 dB to `l5` 46 dB), that `bucket_for_strength()` always returns a band, and that no band hysteresis exists. | `docs/metrics.md` |
| NEW-2 | "Configuration" gives the real load order (defaults, then the `--config` YAML, then validation), says no environment variable overrides a YAML key, and drops the gitignored `config.yaml` copy step. | `CONTRIBUTING.md` |
| NEW-4 | State, config-section, persistence and runtime-file paragraphs and the tree rewritten from `config_defaults.py`, `history/` and `composition.py`; `docs/ai/` pointer corrected. | `apps/server/README.md` |
| NEW-5 | `apps/server/data/` is ignored as a whole (raw runs, per-boot state, DB backups, logs). | `.gitignore` |
| NEW-6 | The four dead "Commands" pointers now point at `docs/testing.md`; the copilot file's real sections are named where it is still cited. | `CONTRIBUTING.md`, `apps/server/README.md`, `docs/README.md` |
| NEW-7 | `make doctor` skips a missing `.venv` candidate and reports the most specific error (the host Python mismatch). | `tools/dev/check_prerequisites.py`, `apps/server/tests/hygiene/test_check_prerequisites.py` |
| NEW-10 | The three-contract table is replaced by the one layer order and a pointer to `pyproject.toml`. | `docs/ai/repo-map.md` |
| NEW-11 | The README's hook bullets describe the gitleaks hooks and point at CONTRIBUTING. | `README.md` |
| NEW-12 | The schema doc's first sentence names the history DB path setting in `configuration_reference.md` (default `data/history.db`, Pi `/var/lib/vibesensor/history.db`); no `--data-dir`. | `docs/history_db_schema.md` |
| NEW-13 | Short glossary (client/sensor, `client_id`/MAC, run, band, `samples_v2`) at the top of the docs index. No rename (another fixer). | `docs/README.md` |
| NEW-14 (part) | Index lists `docs/simulator_realism.md`, `SECURITY.md`, `TECHNICAL_DEBT_LOG.md` and the `AGENTS.md` files; `HARDENING.md` relabelled as a historical fix log; the README no longer claims every component has a README; the runbook's release-readiness recipe is `make ci-full` plus coverage and Docker instead of a restated command list. | `docs/README.md`, `README.md`, `docs/operational-runbooks.md` |
| MIN-5 | The superseded 679-line report design is deleted, with its index row. | `docs/designs/final-report-redesign.md`, `docs/README.md`, `docs/report_pipeline.md` |
| MIN-10 | Unused `pypdfium2` extra and the orphan `benchmark_rfft_backend.py` removed. | `apps/server/pyproject.toml`, `apps/server/tests/live/benchmark_rfft_backend.py` |
| MIN-11 (docs part) | Shipped work-package list and the v4/v5 storage table removed. | `docs/user_journey_gaps.md`, `docs/history_db_schema.md` |
| MIN-13 (Docker part) | `config.docker.yaml` header no longer claims rollback storage and says it matches `config.dev.yaml` today and who loads it. | `apps/server/config.docker.yaml` |
| TST-1 | A push to `main` runs every CI job unfiltered. `main-release.yml` starts only from a green CI run whose event is `push`, and before building checks through the API that the exact SHA it builds has a successful CI push run; that also gates manual dispatch. | `.github/workflows/ci.yml`, `.github/workflows/main-release.yml`, `docs/testing.md` |
| TST-2 | One real-server browser journey: `make test-e2e-browser` builds the UI into the server package, starts an e2e server that serves it plus a simulator, and runs `apps/ui/tests/real_server.record_history.ts` in Chromium with no mocks (place sensors, record, stop, open the diagnosis and car diagram in History; page errors and `console.error` fail it). The CI `integration` job runs it. | `apps/server/tests_e2e/test_e2e_browser_journey.py`, `apps/server/tests_e2e/conftest.py`, `apps/server/tests_e2e/e2e_helpers.py`, `apps/ui/playwright.real.config.ts`, `apps/ui/tests/real_server.record_history.ts`, `apps/ui/package.json`, `apps/ui/biome.json`, `Makefile`, `.github/workflows/ci.yml`, `apps/server/pyproject.toml`, `docs/testing.md` |
| TST-3 | `Elm327Session` tested over `socket.socketpair()` with a scripted adapter (connect, AT init, split prompts, stale input, timeout, dropped link) plus adversarial parser cases. | `apps/server/tests/speed/obd/test_elm327_session.py` |
| TST-5 | `[tool.coverage]` (source `vibesensor`, branch, `fail_under = 92` against a measured 92.9%); `make coverage` runs the `make test` selection without the seed matrix and fails below the floor; CI shards record coverage and a `coverage` job combines them, checks the floor and writes the figure to the job summary. Subprocess coverage was tried and dropped: the boot-check launcher runs a copied file, so it stays unmeasured either way (stated in `docs/testing.md`). | `apps/server/pyproject.toml`, `Makefile`, `.github/workflows/ci.yml`, `docs/testing.md` |
| TST-7 | `apps/server/constraints.txt` pins runtime dependencies, resolved for the Pi by `make update-constraints`, and is used by `make setup`, CI, Docker, release smoke and the release wheelhouse. Not done: an ARM job running the suite. | `apps/server/constraints.txt`, `tools/release/main_release.py`, `.github/actions/setup-backend/action.yml`, `Makefile`, `apps/server/Dockerfile`, `tools/tests/run_release_smoke.py`, `apps/server/tests/hygiene/test_dependency_constraints.py`, docs |
| TST-8 | The `diagnosis` path filter covers every package the benchmark runs through, `pyproject.toml`, `constraints.txt`, all of `tests/test_support/` and `.github/actions/`. | `.github/workflows/ci.yml`, `docs/testing.md` |
| TST-10 (part) | `test_support/udp_transports.py` (`DiscardTransport`, `RecordingTransport`) replaces four per-file transports; `test_polling.py` uses the shared OBD `FakeClock`. | `apps/server/tests/test_support/udp_transports.py`, `apps/server/tests/test_support/sim_pipeline.py`, `apps/server/tests/integration/test_ingest_backpressure_metrics.py`, `apps/server/tests/integration/test_sensor_failure_e2e_pipeline.py`, `apps/server/tests/simulator/test_sim_clock_sync.py`, `apps/server/tests/speed/obd/test_polling.py` |
| TST-11 (part) | `long_sim` marker and `make test-full-suite` removed. | `apps/server/pyproject.toml`, `Makefile`, `docs/testing.md` |
| TST-12 (part) | `make ci-full` = `make ci` + `make contract-drift` + `make test-e2e` + `make test-e2e-browser` + `make release-smoke`; CI's `integration` job calls the same targets. | `Makefile`, `.github/workflows/ci.yml`, `docs/testing.md`, `docs/operational-runbooks.md` |
| TST-13 | The 30-minute benchmark asserts post-analysis under 60 s and traced peak under 160 MiB (about twice one x86 run: 24 s, 71 MB); `weekly-benchmark.yml` runs it weekly and on demand. The orphan RFFT benchmark is gone (MIN-10). | `apps/server/tests/analysis/benchmark_post_analysis_30_minute.py`, `.github/workflows/weekly-benchmark.yml`, `docs/testing.md` |
| TST-14 | The four wall-clock waits now wait for the event (simulator frames, the delayed car-library response), bound GPS reconnects by elapsed time, or allow a second of slack. | `apps/server/tests/simulator/test_scripted_scenarios.py`, `apps/server/tests/simulator/test_sim_clock_sync.py`, `apps/server/tests/speed/test_gps_speed_run_loop.py`, `apps/ui/tests/smoke.cars.spec.ts` |

## Skipped or left to others

| ID | Why |
|---|---|
| NEW-9 | Fixer A removes the port-80 fallback. This workstream only replaced the runbook's "dev fallback" line for the Docker stack, which serves on 8000 by config. The `\|\| curl ...:8000` alternates at the top of `docs/operational-runbooks.md` are left for A to drop with the code. |
| NEW-14 (rest) | The duplicated validation and PR/CI recipes in `.github/copilot-instructions.md`, `.github/instructions/*` and `apps/server/AGENTS.md`, and the `firmware/esp/README.md` tree, are outside this workstream's files. The long bullets in `docs/testing.md` were left as they are; trimming them is a rewrite with no correctness gain. |
| MIN-11 (code part) | The "Retired whole-run data" section of `docs/history_db_schema.md` and the clean-up code belong to fixer A. |
| MIN-13 (rest) | `sensor_frames_from_mappings`, the redundant hygiene asserts and the double `registry.get` belong to other workstreams. Pointing Docker at `config.dev.yaml` was not done: Docker, Compose, the Makefile preflight and the e2e fixture all name the file. |
| TST-10 (rest) | The registry and processor fakes live in `tests/live/`, `tests/recording/` and `test_support/runtime_lifecycle.py`. Fixer A's TST-9 work is in `runtime_lifecycle.py` and the lifecycle tests, and the other fake transports are in `tests/ingest/` and `tests/updates/`, which other fixers edit. Mypy over `tests/test_support` was not added. |
| TST-11 (`smoke`) | The `smoke` marker stays: 12 tests use it, one of them in `tests/analysis/` (another fixer's directory), and removing it buys nothing. |
| TST-12 (keep-awake journey) | The phone dashboard keep-awake smoke journey is UI test code tied to video playback in the container. Not changed. |
| TST-7 (ARM job) | No `ubuntu-24.04-arm` or emulated job runs the wheelhouse; that needs a runner decision. |

## Validation

Run in the worktree with `.venv` (Python 3.13.5).

| Command | Result |
|---|---|
| `make lint` | passed |
| `make typecheck-backend` | passed (410 files) |
| `make coverage` | 4103 passed; 92.9% line+branch, floor 92 met (16 min on a loaded 4-core machine) |
| `make test-e2e E2E_WORKERS=4` | 27 passed |
| `make test-e2e-browser` | passed, 4 runs. The journey fails as expected when its expected corner is changed to the wrong wheel |
| `make contract-drift` | passed; every file `sync-contracts` writes is under the checked paths |
| `make release-smoke` | passed |
| `make benchmark-post-analysis-30min` | passed twice, the second time with the ceilings (post-analysis 24 s, peak 71 MB) |
| `npx playwright test ... -g "slow older model" --repeat-each=3` | 3 passed (TST-14 UI change) |
| `pytest` on the touched integration, simulator, speed tests and the healthy benchmark cases | 356 + 56 passed |
| `make ci-full` | lint, type checks, `make test` (4103 passed), UI unit tests (282 passed) and contract drift passed. `make test-e2e` at its default 6 workers had 1 of 27 time out at 120 s (`test_recording_auto_stops_at_the_configured_cap_e2e`) with the machine's load average at 21-26 on 4 cores from the parallel fixers. That test then passed alone, and the whole suite had passed at 4 workers before. The remaining steps were run by hand afterwards: `make test-e2e-browser` and `make release-smoke` passed |
| workflow YAML | all files under `.github/workflows/` and `.github/actions/` parse with `yaml.safe_load` |

Local browser runs need `PLAYWRIGHT_BROWSERS_PATH` pointing at a folder that
links the container's Chromium 1243 under the revision Playwright 1.64.1
expects (1248). That is a fix for this container, not something the repo needs;
CI installs the matching Chromium.

CI-only and unverified here: the push-unfiltered `changes` outputs, the
`main-release.yml` `workflow_run.event` condition and its `gh api` check, the
coverage artifact upload/download/combine, the Playwright install and browser
step in `integration`, and `weekly-benchmark.yml`.

## Merge notes

- `docs/README.md` changed here (glossary, index rows) and in the audit commit
  `c0133a6`; expect a small conflict.
- `fail_under = 92` leaves 0.9 points of margin. Recheck `make coverage` after
  merging the workstreams that delete or add backend code.
- `apps/ui/package.json`, `apps/ui/biome.json` and the new Playwright config
  are test infrastructure in the UI tree.
- `test_support/sim_pipeline.py` changed by two lines (the shared
  `DiscardTransport`).
- Existing docs still name `logging.app_log_path`. Fixer A's rename of the
  `logging` section should update them.
