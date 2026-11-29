# Test and verification debt review - The Test Skeptic

## Verdict

I came looking for mocks that mock the thing under test and tests that cannot fail, and mostly did not find them. Of roughly 4,000 backend tests, an AST scan turned up eight without an assertion, and each of those is a legitimate "must not raise" check. The diagnosis accuracy benchmark is the real thing: simulator through the production pipeline, with expectations taken from what the scenario injects.

The debt is at the edges, where the green dashboard stops describing the product. The browser never talks to the real server. The release gate trusts a path-filtered "success". The two modules that touch real hardware bytes (the ELM327 socket session and the ADXL345 driver) are never executed by a test. Coverage is a command in a doc with no number behind it. And a stray `test.only` in a smoke spec would pass lint, because lint only warns.

## Suite results and timings

Everything ran in a private copy of the tree under the scratchpad, with its own venv and `node_modules`; the repo was not touched. The machine has 4 cores, Python 3.13.18, and Node 22 (`.nvmrc` asks for 26).

| Suite | Result | Wall time | Notes |
|---|---|---|---|
| `make test` | 4068 passed, 2 failed | 3 m 24 s (10 m 38 s CPU) | Both failures come from my copy having no git index (`test_gitattributes_eol_policy.py`, `test_firmware_build_version.py` read tracked files). Total 4070 matches the debt log. |
| Same selection with `--cov=vibesensor --cov-branch --durations=30 -p no:randomly` | same 4068 / 2 | 5 m 09 s | 93% line and branch combined (31,831 statements, 1,741 missed). 176 `ResourceWarning`s. |
| `npm run test:unit` | 282 passed, 35 files | 9.1 s | Vitest reports 75% of tracked time creating happy-dom, once per file. |
| `make test-e2e` | 27 passed | 1 m 32 s | 6 xdist workers on 4 cores. |

- **Slowest tests:** all 30 slowest are `test_diagnosis_accuracy[...]` cases, 6.8 s to 20.8 s each under coverage. The slowest is `bench-healthy-worn-accessories-every-mount-city-default`. Nothing else in the suite is slow.
- **Coverage by package (line only):** simulator 80.5%, cli 83.7%, updates 86.0%, clock 90.2%, speed 90.5%; every other package is 91% or higher (report 98.3%).
- **Not run:**
  - Playwright smoke: no Chromium in the container, and installing one writes outside the repo copy.
  - `pio test -e native`: PlatformIO is not installed.
  - `make test-diagnostic-matrix`: skipped for time.
  - `make lint` and the type checks: outside this lens.

## Findings (ranked)

### 1. A release can be cut from a commit whose backend tests never ran on it
- Severity: medium (high if `main` ever takes direct pushes or merges without re-run checks)
- Effort to fix: S
- Area: infra
- Evidence:
  - `.github/workflows/main-release.yml:4-10,21` releases on `workflow_run` of CI with `conclusion == 'success'`, or on any `workflow_dispatch` with no CI condition.
  - `.github/workflows/ci.yml:28-70` gates every test job on `dorny/paths-filter`.
  - `docs/testing.md:199` says "Docs-only changes run only the secret scan".
- Why it is debt: CI "success" means "the jobs that were selected passed", and skipped jobs count as success. Inference, from paths-filter's documented behaviour of diffing a push against the previous commit on the branch: if backend commit A lands and its CI goes red, a later UI-only or docs-only commit B gets a green CI that never ran backend tests. The release job then builds B's tree, which contains A. Manual dispatch skips CI entirely. The artefact is an OTA wheel for devices in cars.
- Suggested remedy: make the release job verify the gates on the SHA it builds. Either run the test jobs unfiltered on `push` to `main`, or have the release job require a full unfiltered run (or run `make test` itself) before publishing.

### 2. The built UI is never run against the real server
- Severity: medium
- Effort to fix: M
- Area: ui / tests
- Evidence:
  - `docs/testing.md:158` states the Playwright journeys "mock HTTP with `page.route` and the WebSocket with the fake socket in `tests/smoke.helpers.ts`", against a Vite dev server (`apps/ui/playwright.smoke.config.ts:30-35`).
  - `apps/server/tests_e2e/` drives HTTP only; no browser.
  - Release smoke fetches `/api/health` and `/index.html` and checks the body contains "VibeSensor" (`apps/server/vibesensor/updates/releases/release_validation.py:239-276`). No JavaScript runs.
  - `TECHNICAL_DEBT_LOG.md` (2026-11-28, "Follow-up") records the cost: the server started sending `location_code`, `make ci` passed, and the smoke mocks "had no `location_code`".
- Why it is debt: every browser test asserts the UI against hand-written payloads. The generated TypeScript contracts catch required-field drift but not optional fields or semantics, which is exactly the hole the logged incident went through. A server change that breaks a page while keeping types valid passes all suites. The production bundle (as opposed to the dev server) is never executed by a browser either.
- Suggested remedy: add one or two Playwright journeys to the `integration` job that load the built static UI from the e2e server fixture and walk record, history and report against the simulator.

### 3. The ELM327 wire session has no test
- Severity: medium
- Effort to fix: S
- Area: backend
- Evidence:
  - `apps/server/vibesensor/speed/obd/elm327.py:89-180` (`Elm327Session`: connect, `initialize` AT sequence, `request`, `_drain_input`, `_read_until_prompt`) is uncovered. The module is at 42%, missing lines 100-180.
  - `grep Elm327Session apps/server/tests` returns nothing.
  - `apps/server/tests/speed/obd/test_elm327.py` has four tests, all on the pure parsers.
  - `connection_executor.py:26` and `service.py:58` take a `SessionFactory`, and the tests inject fakes above it.
- Why it is debt: this is the code that talks to a cheap Bluetooth adapter. Prompt detection across chunk boundaries, timeout restore, and a closed-socket read are the realistic failure modes, and none is exercised. The benchmark's "OBD adapter" enters above this layer. The parsers also have no garbage or multi-ECU response cases.
- Suggested remedy: test `Elm327Session` over a `socket.socketpair()` with a tiny scripted ELM emulator (echo, split prompt, silence, close), and add adversarial parser cases.

### 4. The ADXL345 driver is excluded from firmware tests and replaced by a stub
- Severity: medium
- Effort to fix: M
- Area: firmware
- Evidence:
  - `firmware/esp/platformio.ini:57-60` has `lib_ignore = adxl345 ...` for the native env.
  - `firmware/esp/test/test_runtime_sampling/test_main.cpp:11-62` defines its own `ADXL345::begin/read_fifo_entries/read_fifo_samples/...` bodies.
  - The real `firmware/esp/lib/adxl345/adxl345.cpp` (210 lines, including the byte assembly at 162-164) is only compiled by `pio run`.
  - `src/main.cpp` is likewise not included by any test.
- Why it is debt: register setup, FIFO entry count, and little-endian sample decoding are the first link in the measurement chain, and they are verified only by "it compiles". A wrong rate code or sign bug would pass native tests and CI. I could not run `pio test` here.
- Suggested remedy: compile the real `adxl345.cpp` in a native test against a fake `TwoWire` that scripts register reads, and assert the init writes and decoded samples.

### 5. Coverage is a doc sentence with no baseline, config or gate
- Severity: medium
- Effort to fix: S
- Area: tooling
- Evidence:
  - `docs/testing.md:215` says high-risk areas "should stay above the repo baseline when practical".
  - No baseline exists: no `[tool.coverage]` in `apps/server/pyproject.toml`, no `fail_under`, no coverage step in `.github/workflows/ci.yml`, and no coverage setup for Vitest (`apps/ui/vitest.config.ts`).
  - `Makefile:142-144` `coverage` runs `pytest ... tests` with no `-m "not diagnostic_matrix"`, unlike `test` (`Makefile:104-106`).
- Why it is debt: nobody can tell when coverage of `updates` (86% measured) or `speed` drops. `make coverage` also runs the five-seed matrix, so it is far slower than `make test` and less likely to be run. Subprocess coverage is not configured, so code that is tested through a child process reads as untested: `updates/boot_check.py` shows `main()` and `_spawn_supervisor` as missed although `tests/updates/test_boot_check.py:310-333` runs the launcher.
- Suggested remedy: add `[tool.coverage]` (branch, subprocess patching, per-package floor near today's numbers), exclude the matrix from `make coverage`, and publish the number from one CI shard.

### 6. A committed `test.only` in a smoke spec would pass lint
- Severity: medium
- Effort to fix: S
- Area: ui / infra
- Evidence:
  - `apps/ui/playwright.smoke.config.ts` sets no `forbidOnly`.
  - `apps/ui/package.json:8` is `"lint": "biome lint ."` with no `--error-on-warnings`.
  - Probe in my scratch copy: a spec containing `test.only(...)` produced `lint/suspicious/noFocusedTests` as a warning, and `biome lint .` exited 0.
- Why it is debt: inference, since I could not run browsers: Playwright honours `.only` unless `forbidOnly` is set, so CI would run one journey out of 74 and report green. Vitest refuses `.only` when `CI` is set; Playwright does not.
- Suggested remedy: add `forbidOnly: !!process.env.CI` to the Playwright config and make Biome's `noFocusedTests` an error.

### 7. The dependency set that ships to the Pi is not the set CI tested
- Severity: medium
- Effort to fix: M
- Area: infra
- Evidence:
  - `.github/actions/setup-backend/action.yml:21-24`: "pyproject.toml has version floors, not a lockfile, so pip resolves the newest releases at install time", cached per ISO week.
  - `tools/release/main_release.py:196-250` downloads armv7l wheels from PyPI and piwheels at release time and proves only an offline `pip install --dry-run`.
  - `infra/pi-image/pi-gen/validate-image.sh` contains no Python execution.
- Why it is debt: tests run on x86-64 against whatever resolved that week. The Pi gets a separately resolved 32-bit ARM set that no test has imported, let alone run DSP on. Inference: a numpy or scipy release that differs between the two resolutions, or behaves differently on armv7l, reaches devices untested. CI runs are also not reproducible week to week.
- Suggested remedy: commit a constraints or lock file used by both CI and `build-wheelhouse`. Add an emulated or `ubuntu-24.04-arm` job that installs the wheelhouse and runs a short pipeline smoke.

### 8. The diagnosis seed matrix is not triggered by half the code it runs through
- Severity: low to medium
- Effort to fix: S
- Area: infra
- Evidence:
  - `.github/workflows/ci.yml:52-65` lists analysis, data, domain, dsp, ingest, recording, report, simulator, summary and two test files.
  - `apps/server/tests/test_support/sim_pipeline.py` and the benchmark import `vibesensor.app.composition`, `app.config_loader`, `speed.gps_speed`, `speed.obd.service`, `speed.obd.polling`, `live.processing_loop`, `history.history_db` and `common.time_utils`.
  - Not in the filter either: `apps/server/pyproject.toml` (numpy/scipy floors) and the rest of `tests/test_support/`.
- Why it is debt: `docs/testing.md:66` says the matrix "kills mutants the single seed misses". A change to GPS speed ingestion, clock handling, the processing loop or a dependency floor gets only the single seed.
- Suggested remedy: widen the filter to `apps/server/vibesensor/**`, `apps/server/pyproject.toml` and `apps/server/tests/test_support/**`, or run the matrix on every push to `main`.

### 9. Lifecycle tests use unspecced mocks and pin the order they say they do not pin
- Severity: low to medium
- Effort to fix: S
- Area: tests
- Evidence:
  - `apps/server/tests/app/test_lifecycle_startup.py:36-53` builds `LifecycleRuntime` from bare `MagicMock()` for registry, processor, history DB and others.
  - The class docstring at line 66 says "without pinning internal phase plumbing", then lines 82-91 assert the exact order of eight task starts.
  - Mock counts: 29 in each of `test_lifecycle_startup.py` and `test_lifecycle_manager_public_state.py`.
  - `apps/server/pyproject.toml` `[tool.mypy] files = ["vibesensor", "root-helpers"]` leaves tests unchecked.
- Why it is debt: a bare `MagicMock` accepts any call, so a renamed method or changed signature in a collaborator keeps these tests green. Meanwhile a harmless reordering of task starts turns them red. The rest of the suite uses `create_autospec(..., spec_set=True)` (`tests/test_support/web_state.py`), so this is an outlier. Real startup is covered by e2e.
- Suggested remedy: build the runtime with `create_autospec` or the shared stubs in `test_support/runtime_lifecycle.py`, and assert the set of started tasks unless order is a requirement.

### 10. Per-file fakes multiply despite the rule against them
- Severity: low
- Effort to fix: M
- Area: tests
- Evidence:
  - `.github/instructions/tests.instructions.md`: "Do not create per-file fake runtime classes".
  - 50 `class _Fake*/_Stub*` definitions under `apps/server/tests`.
  - Four registry fakes: `recording/conftest.py:62`, `live/test_ws_payload_projection.py:23`, `live/test_processing_loop.py:39`, `test_support/runtime_lifecycle.py:129`.
  - Four processor fakes at the same sites.
  - Two `FakeRunner(CommandRunner)`: `updates/_update_manager_test_helpers.py:38` and `updates/test_update_state_persistence.py:43`.
  - Three fake transports, and five local `_make_processor` helpers.
- Why it is debt: each duck-typed fake is a second definition of an interface, and nothing checks it (no mypy on tests). They drift apart and from production.
- Suggested remedy: consolidate registry and processor fakes into `test_support`, type them against the production protocols, and consider running mypy over `tests/test_support`.

### 11. Dead markers; `make test-full-suite` is `make test-e2e`
- Severity: low
- Effort to fix: S
- Area: tooling / docs
- Evidence:
  - `long_sim` is declared (`apps/server/pyproject.toml:92`) and documented (`docs/testing.md:45`, `Makefile:121` "including long_sim cases"), but no test carries it.
  - So `Makefile:119` and `Makefile:123` select the same 27 tests.
  - `smoke` (`pyproject.toml:93`) is on 11 hygiene tests and one parameter; no command selects it.
- Why it is debt: the docs promise a longer tier that does not exist. Anyone running the "full suite" for extra assurance gets none.
- Suggested remedy: delete the two markers and `test-full-suite`, or add real long simulated runs.

### 12. `make ci` is a subset of CI with no local "everything" target
- Severity: low
- Effort to fix: S
- Area: tooling
- Evidence:
  - `Makefile:113` is `ci: lint typecheck test ui-test`.
  - CI also runs `pip check`, contract drift, `make test-e2e`, release smoke, UI smoke and firmware (`.github/workflows/ci.yml:100-290`).
  - The debt log verifies recording and analysis refactors with "`make ci` passed", although `docs/testing.md:11` says such changes also need `make test-e2e`.
  - The same log records a smoke failure found only on GitHub, and a phone dashboard journey that cannot pass in the local container.
- Why it is debt: the documented pre-push gate is weaker than the merge gate in the areas with the most integration risk, and one journey is accepted as locally red.
- Suggested remedy: add a `make ci-full` (ci + sync-contracts diff + test-e2e + UI smoke), and make the keep-awake journey skip explicitly when video playback is unavailable.

### 13. Performance and memory have no gate; the 30-minute recording is opt-in
- Severity: low
- Effort to fix: M
- Area: tests
- Evidence:
  - `benchmark_*.py` files are not collected by default and no workflow mentions them.
  - `apps/server/tests/analysis/benchmark_post_analysis_30_minute.py:46-71` is the only test I found that is described as a 30-minute recording; it records time and peak bytes but asserts only the diagnosis.
  - `tests/live/benchmark_rfft_backend.py` is referenced nowhere outside its own docstring.
- Why it is debt: the target is a Raspberry Pi. A post-analysis memory or time regression at realistic recording length has no automated tripwire, and files that never run can rot unnoticed.
- Suggested remedy: run the 30-minute benchmark on a schedule with a generous asserted ceiling on `post_analysis_peak_bytes` and `post_analysis_s`.

### 14. A few real-time sleeps with wall-clock bounds
- Severity: low
- Effort to fix: S
- Area: tests
- Evidence:
  - `tests/simulator/test_scripted_scenarios.py:337,384` blocks the loop with `time.sleep(0.3)` and asserts `marks[2][1] < 1.4`.
  - `tests/simulator/test_sim_clock_sync.py:246-252` sleeps 0.4 s and expects at least 3 frames.
  - `tests/speed/test_gps_speed_run_loop.py:326-329` sleeps 0.5 s and asserts `1 <= connection_count <= 4`.
  - `apps/ui/tests/smoke.cars.spec.ts:762` uses `waitForTimeout(1000)`.
- Why it is debt: these run under `-n auto` on shared runners. All passed in my runs, so the flake risk is an inference. Elsewhere the suite uses virtual clocks.
- Suggested remedy: drive these through an injected clock or sleep as the benchmark does, or widen the bounds.

### 15. Unclosed SQLite connections surface only under coverage
- Severity: low
- Effort to fix: S
- Area: tests
- Evidence: the coverage run printed 176 `ResourceWarning: unclosed database in <sqlite3.Connection ...>`, attributed to unrelated tests (for example `tests/ingest/test_registry_sequence_policy.py`). The plain `make test` run printed none. `filterwarnings` (`apps/server/pyproject.toml:96`) has no `error` entry.
- Why it is debt: some tests or fixtures leave `HistoryDB` connections for the garbage collector. I did not find which ones; the warning lands on whichever test is running when collection happens.
- Suggested remedy: turn `ResourceWarning` into an error in `filterwarnings` and fix the leaking fixtures it exposes.

## Things I checked and found fine

- **Tests that cannot fail:** the AST scan found eight assertion-free tests, all deliberate "does not raise" or helper-asserting cases (for example `test_close_is_idempotent`, `test_unknown_run_404_matrix`).
- **Skips and retries:** no `xfail`, one `skipif` (`setpriv` missing), and no rerun or flaky plugin in any of the three stacks.
- **The accuracy benchmark:** expectations come from scenario ground truth. The seed matrix catches only `AssertionError`, so crashes still fail the test.
- **Shared web test state:** `FakeState` uses `create_autospec(..., spec_set=True)` plus real in-memory settings and history.
- **Pi image guardrails:** `test_pi_image_static_guardrails.py` mutates unit files and checks that the validator rejects them, rather than pinning text.
- **Sharding:** `--shard` splits in node-id order, so shards are deterministic and jointly complete under `pytest-randomly`.
- **E2E markers:** every `tests_e2e/test_*.py` carries `pytest.mark.e2e`, so `-m e2e` drops nothing.
- **The CI job table in `docs/testing.md`** matches `ci.yml` (jobs, shard counts, path lists).
- **Boot-check launcher:** tested as a real subprocess, though coverage does not see it.
- **UI unit tests:** timers are stubbed, not slept on. `fetch_stub.ts` fails unrouted requests, and `ws_contract.spec.ts` has compile-time guards against contract regressions.
