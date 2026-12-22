# Domain model

The core objects are in `apps/server/vibesensor/domain/`; each class says what
it holds. This page has only the choices behind them.

```text
Car --copied at Start--> the run's CarSnapshot --stored--> RunCarMetadata
stored run -> TestRun (findings, top causes, driving segments) -> diagnosis -> report
```

- **One run is the largest unit.** Each recording is analysed on its own; there
  is no case or aggregate above `TestRun`, and History lists runs.
- **Recording and analysis are separate objects.** `ActiveRun`
  (`recording/active_run.py`) guards start and stop while recording. `TestRun`
  is what the analysis found afterwards. `RunStatus` is the stored state only.
- **A run keeps its own copy of the car**, so editing or deleting the car later
  changes no old run. A run may have no car.
- **Samples have no objects.** Raw capture, spectra and the drive table stay
  arrays and columns for speed; typed objects start at findings.
- **Report views, History records and API payloads word or carry conclusions.**
  They never decide one.
- **Rules live in the domain object, checked when it is built.** Settings stores
  and codecs clean their input and then build the object; they do not repeat its
  rules. For example, `Car` keeps the final-drive axle consistent with the drive
  layout, works out the driven axles and propshaft instead of storing them, and
  keeps no engine for an EV.
- **What a run can test is one rule**, `capture_capabilities`, shared by the
  readiness check before Start, the source checks after the run and the car
  pages.

Which package may import which is in `.github/copilot-instructions.md` and
enforced by the import contracts in `apps/server/pyproject.toml`. The order
formulas are in [order_tracking.md](order_tracking.md).
