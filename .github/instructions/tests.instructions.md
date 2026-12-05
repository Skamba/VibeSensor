---
applyTo: "apps/server/tests/**"
---
Backend test rules. Use `docs/testing.md` for the concise test map and command router.

- Put new tests in `apps/server/tests/<package>/`, matching the backend package under test (for example `tests/recording/`). Reserve `integration/` for cross-cutting regressions and `hygiene/` for guards.
- Import shared helpers as `from test_support.X import Y`; do not use `from tests.test_support` or mutate `sys.path`.
- Diagnosis accuracy is asserted end to end by `tests/integration/test_diagnosis_accuracy_benchmark.py` (simulator drives through the real pipeline via `test_support/sim_pipeline.py`); add a benchmark case for new diagnosis behaviour instead of hand-placed peak fixtures, and declare its expectations from what the scenario injects.
- Use `test_support/findings.py` factories for finding payloads, `test_support/synthetic_samples.py` for the few hand-built analysis rows a focused test needs, and `test_support/raw_capture_fixtures.py` for post-analysis inputs. Do not create local duplicates.
- Replace helper re-exports with direct imports unless the helper adds real logic.
- Prefer new focused test modules over adding to large omnibus regression files.
- Test observable behavior, not source strings. Do not use `inspect.getsource` or `ast.parse` on production code in pytest (Ruff `TID251` enforces this); express import-direction rules as import-linter contracts in `apps/server/pyproject.toml`.
- Do not create per-file fake runtime classes. Use the shared `FakeState` from `test_support/web_state.py` (the `fake_state` fixture in `conftest.py` builds one; its attributes mirror `vibesensor.web.router.WebServices`) and customize it via constructor arguments. Prefer real objects (tmp_path / in-memory SQLite `HistoryDB`) over fakes where cheap.
- Do not add private production bridge/shim methods solely for test access; test sub-components directly.
- Focused validation: `pytest -q apps/server/tests/<module>/` from repo root, or `../.venv/bin/python -m pytest tests/<module>/ -q` from `apps/server` when the repo-managed backend environment must be pinned.
- Unclosed SQLite connections, files and sockets fail the suite (`filterwarnings` in `apps/server/pyproject.toml` makes `ResourceWarning` an error). The root `conftest.py` closes every `HistoryDB` a test opens; close anything else you open (`contextlib.closing(sqlite3.connect(...))`, `server.server_close()`), and stop background workers in the fixture that starts them.
- Tests never reach beyond loopback: the root `conftest.py` fails a test that resolves or connects to another host, even if the code under test swallows the error. Inject a fake fetcher or client (for example `OfflineReleaseFetcher` in `tests/updates/_update_manager_test_helpers.py`) or serve the answer from a local `HTTPServer`.
