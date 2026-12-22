---
applyTo: "**"
---
Workflow, documentation and safety rules for every task. Repo invariants and the PR flow are in `.github/copilot-instructions.md`.

## Work loop
- Inspect the repo instead of guessing. Verify current behavior before rewriting, and fix root cause rather than symptoms.
- For medium/large tasks, start with an explicit checklist plan. For user-requested trackers, create and update the tracker as work progresses.
- Continue autonomously through obvious safe next steps, including branch-caused test/CI failures. Stop only when complete and validated, explicitly blocked, or the user pauses.
- Keep scope to the request, direct callers, root-cause fixes, and clearly adjacent regressions found during validation.
- If blocked by credentials, hardware, external services, or unrelated failures, state the blocker and evidence plainly.
- Use focused reads and searches; skip generated/build/cache/vendor artifacts unless debugging them.

## Simplicity and architecture
- Prefer one owner, one code path, and one source of truth.
- Prefer direct fixes over new abstractions. Add indirection only for a concrete second consumer or clear maintainability win.
- Do not add speculative config knobs, shims, deprecated aliases, compatibility adapters, fallback paths, duplicate implementations, or old/new parallel paths unless explicitly required.
- When replacing behavior, update callers and remove obsolete paths in the same change. Breaking internal-only interfaces is allowed when cleaner; this repo owns both producers and consumers.
- Keep route handlers thin HTTP translators; put business logic in independently testable services/use cases.
- Do not duplicate utility functions. Exception: standalone tooling that cannot import the server package may carry a local copy with a comment pointing to the primary source.
- Put executable logic in code, not docs/json/txt wrappers. Move large inline data to appropriate data files.

## Documentation
- Update the affected docs, runbooks, READMEs, repo map and instructions when behavior, contracts, commands, config, paths, or user-facing operations change. Search for the touched symbols, paths and commands with `rg`; do not browse all docs unless the task is documentation-wide.
- Write what is true now and why. No history ("previously", "was moved", dated notes): git has it. Rewrite or remove stale text instead of layering caveats.
- State a fact or recipe once, in the document that owns it, and link to it.

## Validation
- Run targeted tests while iterating, then `make ci` before pushing (`docs/testing.md`). Do not run heavy unrelated builds.
- Changes to HTTP/WS flows, runtime wiring, static asset serving, the dev stack or live UI flows also need the process-backed suites: `make test-e2e` and `make test-e2e-browser`.
- If a refactor changes seams, update tests to validate current behavior instead of obsolete internals.
- Completion reports must state files changed, validation run, skipped validation with reasons, and whether docs/AI guidance were updated or unnecessary.

## Security and CI hygiene
- Do not commit secrets, local credentials, `.secrets.act`, tokens, certificates, or device-specific private data.
- Do not weaken authentication, validation, update integrity checks, network safety, or offline-first device defaults.
- Keep CI steps maintainable. If workflow tests need new dependencies, declare them in the owning package config.
- Avoid embedding secrets in workflows; use repository secrets.
