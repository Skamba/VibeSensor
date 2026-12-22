Entry point for AI agents: repo-wide rules and where to find the rest. When you shorten it, keep the guardrails; move area rules to the area file instead of dropping them.

## Where the rules are
- Every task: `.github/instructions/general.instructions.md` (workflow, docs, safety).
- By area, in `.github/instructions/`: `backend`, `backend-updates` (the updater), `frontend`, `firmware`, `pi-image`, `tests` (`*.instructions.md`; each names its paths in `applyTo`).
- Commands, test placement and CI jobs: `docs/testing.md`. Documentation index: `docs/README.md`.
- Car wizard, speed source, readiness, source checks and report/History wording follow the principles in `docs/user_journeys.md`; open gaps are in `docs/user_journey_gaps.md`.
- `docs/ai/repo-map.md` says who owns what; open it only when `rg`, file names, imports and tests do not. Do not add more files under `docs/ai/`.

## Repo invariants
- VibeSensor contains a Python backend (`apps/server/`), TypeScript/Vite UI (`apps/ui/`), ESP32 firmware (`firmware/esp/`), and Raspberry Pi image build (`infra/pi-image/`).
- Raw ingest/sample acceleration may use g; post-stop analysis outputs expose vibration strength/intensity in dB. Only the persisted `diagnosis` block reports amplitude at the diagnosed order in mg, always next to its dB above floor (`docs/metrics.md`).
- Users see confidence only as one of three action-defined levels (Strong / Moderate / Weak); never expose a confidence percentage in the UI or the PDF.
- Canonical dB math: `apps/server/vibesensor/dsp/vibration_strength.py::vibration_strength_db_scalar()`.
- Static config that does not change between deployments belongs in Python constants, not runtime file loaders.
- Internal shared logic stays in the server package. Generated UI constants come from backend sources (`vibesensor.domain`, `vibesensor.dsp`).
- Backend code lives in per-feature packages under `apps/server/vibesensor/`; `common/` holds only small cross-cutting helpers (JSON, time, logging, errors, units, process env settings, the privileged helper client). Runtime bootstrap/subprocess orchestration belongs in `app/` or the owning feature package.
- Root on the Pi runs only root-owned code: the stdlib-only scripts in `apps/server/root-helpers/`, copied to `/usr/local/lib/vibesensor` and run with `/usr/bin/python3 -I`. They never import `vibesensor` or touch the service user's venv; constants they need are copied and pinned by parity tests.
- Pi hotspot provisioning is offline-first; required packages are baked into the image. Pi image outputs must be deterministic and self-validated.

## Backend/domain boundaries
- Domain objects own classification, ranking, lifecycle, and computation. Code at persistence, transport, PDF, and HTTP edges translates; it does not duplicate domain logic.
- Import every name from the module that defines it; package `__init__.py` files stay empty or docstring-only (no re-export facades).
- Annotate collaborators with their concrete class (use `if TYPE_CHECKING:` imports to avoid runtime cycles). Add a `Protocol` only for two or more real implementations or a seam the real class cannot serve cheaply in tests (hardware, subprocess, network).
- Wire services with plain constructor calls in `apps/server/vibesensor/app/composition.py`; do not add `*Deps`/`*Bundle` wiring layers.
- Summary/run/settings codecs live with the feature that owns the data (`summary/`, `recording/`, `settings/`); do not rebuild payload-driven business logic in report/history/web consumers.
- Package dependencies are enforced by the one import-linter layers contract in `apps/server/pyproject.toml`, top to bottom: `cli`/`simulator` > `app` > `web` > `analysis` > `report` > `history` > `summary` > `health` > `recording` > `live` > `ingest`/`dsp` > `power`/`settings`/`updates`/`hotspot` > `clock`/`speed` > `domain`/`common`. A package imports only packages below it, so the live path never imports post-run packages and `report` never imports `analysis`. Its `ignore_imports` lists the one known cycle (recording reusing analysis for post-analysis and the guided-test rules); do not add to it. Annotation-only imports are exempt.

## Validation
- Run the check that matches the change while you work (`docs/testing.md`, "Which check for which change") and `make ci` before pushing.
- Documentation or instruction-only changes need no local gate.

## PR/CI flow
- Branch from latest `main`, open a PR to `main`, and watch checks with `gh pr checks <PR_NUMBER> --watch`; merge with `gh pr merge --squash` once green unless the user explicitly wants watch-only.
- Inspect failing annotations, failing test names, and concise log tails; do not paste full CI logs into context.
- Fix failures caused by the branch, push, and re-watch until required CI is green and the PR is merged. Do not merge on red required checks; document unrelated or flaky blockers.
