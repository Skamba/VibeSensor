# Technical debt log

Decisions that stand and debt that is known and still open. What was paid off,
and how each change was checked, is in the git history (`git log -p --
TECHNICAL_DEBT_LOG.md` has the dated entries this file held until 2026-12-22).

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
- Decided on 2026-12-05:
  - The PDF does not support Thai or the Indic scripts: they need a shaping
    engine (HarfBuzz, a native dependency) and a font per script. A test checks
    that such a name never breaks the report. `docs/design_language.md` lists
    the supported scripts.
  - The boot launcher's fork and exec (`updates/boot_check.py`) do not count in
    line coverage: it runs as a copy of the module installed into each slot.
    Real-process tests cover it as systemd runs it.

## Waiting for another change

- The OBD admin helper's `allow_timeout` path is never used. Removing it
  changes `ROOT_SIDE_DIGEST`, and every device then needs its root side
  reinstalled by hand over SSH, so it goes with the next root-side change that
  needs a reinstall anyway.

## Open

- `recording` and `clock` reach `HistoryDB` directly, so the store cannot move
  below them.
- No ARM CI job builds the wheelhouse.
- mypy does not cover the tests.
