# Testing

Which check covers which change, where tests go, and how CI maps to local commands.
The Makefile is the executable truth; bare `make` lists every target.

## Which check for which change

| Change | While you work | Also before pushing |
|---|---|---|
| Documentation or instructions only | nothing | nothing |
| Backend source | `make lint`, `make typecheck-backend`, `pytest -q apps/server/tests/<package>/` | `make ci` |
| API payloads, generated contracts, constants shared with the UI | `make sync-contracts`, `make ui-typecheck` | `make ci` |
| Simulator, UDP ingest, recording, post-analysis, persistence | the package's tests | `make ci`, `make test-e2e` |
| Diagnosis (anything the analysis decides) | `pytest -q apps/server/tests/analysis/` and the [accuracy benchmark](#diagnosis-accuracy-benchmark) | `make ci`, `make test-diagnostic-matrix` |
| What a page reads from the server | `make ui-typecheck`, `make ui-test` | `make ci`, `make test-e2e-browser` |
| UI logic or layout | `make ui-typecheck`, `make ui-test` | `make ci`; `cd apps/ui && npm run test:smoke` for page journeys, `npm run build` for bundling |
| Firmware | `cd firmware/esp && pio run` | `pio test -e native`; `python tools/firmware/generate_protocol_contract_fixtures.py --check` for the protocol |
| Pi image | the [narrowest build](#pi-image) | |

- `make ci` runs lint, backend and UI type checks, backend tests and UI unit tests.
- `make ci-full` adds what the CI `integration` job runs: `make contract-drift`,
  `make test-e2e`, `make test-e2e-browser` and `make release-smoke`. It leaves out
  the UI smoke journeys, the seed matrix and firmware.
- `make lint` needs `shellcheck` on the host. The browser suites need Playwright's
  Chromium: `cd apps/ui && npx playwright install chromium`.
- `make format` is the only Python formatter.
- If `make sync-contracts` rewrites files on a clean checkout, rerun `make setup`:
  its output depends on the installed Pydantic, which `apps/server/constraints.txt`
  pins. A new Pydantic arrives with `make update-constraints`; regenerate the
  contracts in the same change.

## Backend tests

### Where they go

`apps/server/tests/` mirrors the backend packages: a change to
`vibesensor/<package>/` starts in `apps/server/tests/<package>/`. Do not create
test roots that match no package. The exceptions:

- `integration/`: cross-cutting cases that neither the accuracy benchmark nor the
  e2e suite can reach.
- `hygiene/`: run deploy and tooling scripts and assert their output, or guard real
  drift. Do not pin source or config text, exception bases, or anything `make
  sync-contracts`, mypy or import-linter already enforces.
- `root_helpers/`: the root-side scripts outside the package.
- `test_support/`: shared helpers. The car-library data validator that the settings
  tests gate on lives in `tools/car_library/car_library_validation/`.

Module basenames must be unique across the tree (it has no `__init__.py` files).

### Rules

- Configuration is in `apps/server/pyproject.toml`. Order is random
  (`pytest-randomly`); reproduce a failure with the printed
  `--randomly-seed=<seed>` and fix the order dependence.
- Use `pytest-httpx` at outbound HTTP boundaries.
- Import-direction rules are import-linter contracts in the same file. Tests must
  not parse or inspect production source (Ruff `TID251` bans `ast.parse` and
  `inspect.getsource` in tests).
- A temporary migration or absence test names the boundary it protects and goes
  once a test of the current behaviour exists.
- Clear a cached helper's cache in a test that patches the files, paths or state
  behind it.
- Markers: `e2e`, `browser` (needs a built UI and Chromium), `smoke`, and
  `diagnostic_matrix` (the benchmark's extra seeds, left out of `make test`).
- `--shard=INDEX/COUNT` (`apps/server/tests/conftest.py`) keeps every COUNT-th
  selected test, as CI does: `PYTEST_ADDOPTS=--shard=2/8 make test-diagnostic-matrix`.

### Coverage

`make coverage` runs the `make test` selection with line and branch coverage and
fails below `fail_under` in `apps/server/pyproject.toml`; `COV_OPTS="--cov-report=html"`
adds a report. Code that a test runs in a child process reads as missed. The floor
sits a little under the measured figure: raise it when coverage rises, and do not
lower it to land a change.

## Process-backed e2e

`make test-e2e` (`E2E_WORKERS=<n>` sets the workers) runs
`apps/server/tests_e2e/`. Tests drive a real server over HTTP and send it data with
the simulator.

- `conftest.py` starts one server process per xdist worker (`e2e_server`) with its
  own runtime directory and free loopback ports. Tests on a worker share it one
  after the other, so each restores the settings, sensors and runs it touches: use
  the `restore_speed_source` and `restore_language` fixtures, and call
  `remove_all_sensors` when you assign locations (assignments persist by sensor id,
  and simulated ids are the same every time).
- The worker holds its HTTP and GPS ports with a bound, never-listening
  `SO_REUSEPORT` socket: Granian and the simulator's GPS feed listen with
  `SO_REUSEPORT`, so without it two workers could silently share a port.
- Tests that need their own server use `capped_e2e_server` (recordings auto-stop
  early) or `power_cut`, whose `cut_and_restore()` kills the server mid-run and
  starts it again on the same data.
- `run_simulator` runs to completion, `start_simulator` and `finish_simulator` in
  the background. A `speed_kmh` is reported as a GPS receiver; `gps=False` types it
  in by hand instead.
- A capture that must finish post-analysis needs at least
  `ANALYZABLE_SIM_DURATION_S` (two analysis windows). `_wait_complete` waits for it
  and fails at once when the run ends in `error`.
- A failing test appends the server and app log tails to the pytest report.

`make test-e2e-browser` is the one place a browser meets the real server. It builds
the UI, starts a server and a simulator, and runs
`apps/ui/tests/real_server.record_history.ts` in Chromium with nothing mocked: place
four sensors, record, stop, and read the diagnosis in History. A page error or
`console.error` fails it. Add to this journey when a page starts reading a new
server field; keep per-page detail in the smoke journeys.

## Diagnosis accuracy benchmark

`apps/server/tests/integration/test_diagnosis_accuracy_benchmark.py` is the accuracy
oracle. Its drives are in `benchmark_drives.py`, what it checks on each in
`benchmark_checks.py`. Every simulator scenario and a hundred or so benchmark drives
go through the real pipeline in-process on a virtual clock
(`test_support/sim_pipeline.py`: simulated sensors, UDP ingest, clock sync, DSP,
recording with raw capture, post-analysis, report view), about 5 s per drive.

- **Expectations come from what a scenario injects**, never from analysis code:
  verdict, source, corner, order, confidence level, the order frequency from the
  test's own tire and ratio math, and the report's text. A drive with two real faults
  accepts either (`Case.second_fault`).
- **Cases cover the conditions a real drive brings**: cars (`Case.cars`), sensor
  layouts, frame loss, congested Wi-Fi and late clock sync, GPS and OBD speed with
  their errors, measured RPM, lower gears, guided steps, healthy cars with residual
  imbalance, two faults at once, and confounders such as flat spots, loose or
  slipping sensors and noisy accessories. The fields of `Case` document each one.
- **CI runs one sensor-id seed per case.** `make test-diagnostic-matrix` repeats each
  over five more seeds and requires 4 of 5: it catches regressions the single seed
  misses.
- **Every analysis rule should be justified by a case it changes for the better.** A
  rule that changes no realistic case is a candidate for deletion. Fix a miss at its
  root cause; do not list it as an expected failure. A case that cannot pass on the
  realistic road names why (`Case.idealised_floor`).
- A new simulator scenario needs a ground-truth entry here. Prefer adding a case over
  hand-built peak fixtures in `tests/analysis/`.

Fault levels are tuned by default, and CI gates on those. Faults sized in grams and
newtons are a measured yardstick, not a gate: `tools/dev/physical_fault_tally.py`
(`cases` or `limits`, about 20 minutes each at 12 workers; `--workers`, `--out`).
Its results, and the physics and sources behind all of this, are in
[simulator_realism.md](simulator_realism.md).

### Simulated road resonances

The road shakes the car with broadband noise, and the car's structural modes ring in
it: a hump of noise about each mode's frequency, the same at every speed, not a line.
`simulator/profiles.py` gives every profile `road_resonances` (`RoadResonance`:
frequency, Q, RMS mg per axis at 100 km/h) and a `road_roughness` scale.

| Mode (default) | Hz | Q | mg (x, y, z) | Basis |
|----------------|----|---|--------------|-------|
| Wheel hop | 12 | 2.5 | 3, 2, 6 | unsprung mass on the tyre, 10-15 Hz, damping ratio about 0.2 (Gillespie, *Fundamentals of Vehicle Dynamics*, ch. 5) |
| Body bending/torsion | 24 | 8 | 1.5, 1, 2.5 | trimmed-body first global modes 20-35 Hz at 3-6 % damping |
| Steering column/mirror | 33 | 15 | 1, 1.5, 1 | column and mirror modes 30-40 Hz, lightly damped |

- Level grows with the square root of the speed: ISO 8608 road displacement roughness
  falls with the square of the spatial frequency, so the acceleration a fixed mode
  sees grows as `v^0.5`. Each rougher ISO 8608 class doubles it (`road_roughness` 2,
  4, ...).
- The defaults are modest on purpose: a few mg per mode, against the 0.2-0.5 m/s²
  (20-50 mg) frequency-weighted whole-body levels ISO 2631-1 surveys of cars on
  normal roads find at the seat (Paddan & Griffin, J. Sound Vib. 253(1), 2002). The
  benchmark's strong modes (`_SEAT_MODE`, 15 Hz Q 6 at 40 mg vertical; `_WHEEL_HOP`,
  13 Hz Q 3 at 60 mg) are a car whose one mode carries most of that.
- These are literature ranges, not measurements; real drives are needed to calibrate
  the levels and Q per car.

## Performance benchmarks

Opt-in evidence, not default validation:

```bash
make benchmark-backend BENCHMARK_OPTS="--benchmark-save=baseline"
make benchmark-post-analysis-30min BENCHMARK_OPTS="--benchmark-save=post-analysis-30min"
make benchmark-compare-backend
```

Direct pytest runs need `-o addopts=''`, because the default xdist options disable
benchmark mode. The 30-minute benchmark takes about 3 minutes on x86 and asserts
ceilings on post-analysis time and peak memory, about twice one x86 measurement.
`weekly-benchmark.yml` runs it weekly, so a regression at a realistic recording
length shows there before it shows on a Pi.

## Frontend tests

| Layer | Command | Use for |
|---|---|---|
| Static | `make ui-typecheck` | format, lint, unused code, types |
| Unit | `make ui-test` | page models, payload decoders, poll/ws/live helpers, the spectrum renderer, `api/*` wrappers |
| Smoke | `cd apps/ui && npm run test:smoke` | per-page journeys (`tests/smoke.<page>.spec.ts`) on a real Vite server, with the backend mocked |
| Real server | `make test-e2e-browser` | one journey through the built UI against the real server |

Rendered behaviour belongs in the smoke journeys. Their shared fixture
(`tests/smoke.helpers.ts`) fails a journey on an `/api` call that no route answers, an
uncaught error, or a console error. `tests/fetch_stub.ts` does the same for the unit
tests of the `api/*` wrappers.

## Pi image

```bash
BUILD_MODE=app ./infra/pi-image/pi-gen/build.sh          # packaged app artifacts
BUILD_MODE=image ./infra/pi-image/pi-gen/build.sh        # image-stage logic
./infra/pi-image/pi-gen/validate-image.sh [artifact]     # an existing image
```

Use `BUILD_MODE=all` only when both layers changed. `make release-smoke` checks the
packaged server and UI; it complements image validation and does not replace it. A
manual run of `weekly-pi-image.yml` with `publish` off builds an image as a workflow
artifact.

## CI job reference

Blocking jobs live in `.github/workflows/ci.yml` and reuse the local targets:

| Job | Runs when | Local equivalent |
|---|---|---|
| `secret-scan` | always | gitleaks |
| `backend` | backend paths | `pip check`, `make lint`, `make typecheck-backend` |
| `backend-tests` (2 shards) | backend paths | `make test` |
| `coverage` | after `backend-tests` | `make coverage` (combines the shards' data) |
| `frontend` | frontend paths | `make ui-typecheck`, `make ui-test` |
| `ui-smoke` | frontend paths | `cd apps/ui && npm run test:smoke` |
| `diagnosis-matrix` (8 shards) | any package the benchmark runs through, the dependency pins, or `tests/test_support/` | `make test-diagnostic-matrix` |
| `integration` | backend or frontend paths | `make contract-drift`, `make test-e2e`, `make test-e2e-browser`, `make release-smoke` |
| `firmware` | firmware paths | the protocol fixture check, `pio test -e native`, `pio run -e m5stack_atom -e esp32-c3-devkitm-1` |

The `changes` job holds the path filters. On a pull request that only touches
documentation, only the secret scan runs. A push to `main` always runs everything: the
filter compares a push only with the commit before it, so a filtered green run would
not cover code an earlier push brought in.

Other workflows:

- `main-release.yml` builds the wheel, the Pi dependency wheelhouse and the firmware,
  only from a commit whose CI push run on `main` was green. The wheelhouse uses the
  same `apps/server/constraints.txt` as CI, so devices get the versions the tests ran
  against (as armv7l builds; no CI job runs the suite on ARM).
- `weekly-benchmark.yml`, `weekly-pi-image.yml` (publishes the image; manual runs only
  with `publish` set) and `codeql.yml`.

[act](https://github.com/nektos/act) can run the workflows locally when you need
GitHub or Docker parity: `act -j backend -W .github/workflows/ci.yml`. It needs no
secrets. Do not use it for `weekly-pi-image.yml`, which needs GitHub's
`ubuntu-24.04-arm` runner; `.actrc` leaves that label unmapped on purpose.
