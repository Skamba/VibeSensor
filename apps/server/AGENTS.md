# Backend agent guidance

- Repo rules: `../../.github/copilot-instructions.md`; backend rules: `../../.github/instructions/backend.instructions.md`; updater: `../../.github/instructions/backend-updates.instructions.md`; tests: `../../.github/instructions/tests.instructions.md`.
- Ownership lookup: `../../docs/ai/repo-map.md`; domain graph: `../../docs/domain-model.md`.
- Checks: `make lint`, `make typecheck-backend`, and `pytest -q apps/server/tests/<module>/`; add `make sync-contracts` and `make ui-typecheck` for API payloads, generated contracts, or shared constants.
