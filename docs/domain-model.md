# Domain model

## Purpose of this document

This document describes the VibeSensor domain model as the code has it. Every
name below is a class in `apps/server/vibesensor/` (the module is given in the
"Where the concepts live" table), so `rg "class <Name>"` finds it.

It is a model reference, not a progress log, migration journal or roadmap.

## Core domain model overview

The model is centred on one analysed run:

- `TestRun` is the analysed run aggregate: the run's findings, its top causes,
  and driving segments.
- `Finding` is a surfaced run-level conclusion within a `TestRun`.
- `Run` is the recording-time lifecycle object (start/stop guards while
  recording).

There is no aggregate above `TestRun`: each recorded run is analysed on its
own, and History lists runs, not cases.

`Car` is the vehicle under test. A run carries a frozen copy of it:
`CarSnapshot` (in `RunContextSnapshot`) while recording, and `RunCarMetadata`
in the persisted `RunMetadata`. `OrderReferenceSpec` is a supporting value
object of the car context for tire geometry and driveline/reference-order
interpretation; `CarOrderReferenceStatus` says where each reference came from.
What those references let a run test (the per-family capabilities) is one rule,
`capture_capabilities` in `domain/capture_readiness.py`, used by the live
readiness, the post-run source checks and the car pages.

See `docs/order_tracking.md` for the shared order-band math and
matching/scoring flow built on top of `OrderReferenceSpec`.

The diagnostics / reconstruction / interpretation layer uses these supporting
typed internal concepts:

- `RunMetadata` (`recording/run_schema.py`): the typed persisted run metadata
  the analysis reads, distinct from the raw metadata JSON in storage.
- `OrderMatchObservation`: one observed match between measured behaviour and
  an order/reference hypothesis.

These are not aggregate roots, not API-first models and not report/view
payloads, and they do not replace `TestRun`, `Finding` or `Run`.

The model also draws an explicit internal performance boundary. Raw capture,
DSP, and other high-volume sample-processing representations stay arrays and
columns (`SampleColumns`, the drive table, `SamplePeaks`) inside that
performance-sensitive subsystem. There is no per-sample domain object. Stable
diagnostics meaning sits above that boundary in typed concepts.

The report's `ReportView` (`report/view_model.py`) and History's records
(`HistoryRunListEntry`, `StoredHistoryRun` in `history/records.py`) are
boundary-facing derived representations, not core diagnostic truth.

See `docs/run_lifecycle.md` for the recording/persistence/post-analysis
orchestration built around `Run`.

## Where the concepts live

| Concept | Module |
|---|---|
| `TestRun` | `domain/test_run.py` |
| `Finding` | `domain/finding.py` |
| `FindingEvidence` | `domain/finding_evidence.py` |
| `VibrationSource`, `FindingKind`, `ConfidenceLevel`, `DiagnosisVerdict` | `domain/finding_types.py` |
| `LocationHotspot` | `domain/location_hotspot.py` |
| `Run` | `domain/run.py` |
| `RunStatus` | `domain/run_status.py` |
| `RunContextSnapshot` | `domain/run_context.py` |
| `SpeedSourceKind` | `domain/speed_source.py` |
| `CaptureReadiness`, `CaptureReadinessCheck`, `CaptureCapabilities` | `domain/capture_readiness.py` |
| `DrivingSegment`, `DrivingPhase` | `domain/driving_segment.py` |
| `OrderMatchObservation` | `domain/order_match.py` |
| `Car`, `CarSnapshot`, `CarOrderReferenceStatus` | `domain/car.py` |
| `OrderReferenceSpec` | `domain/order_reference.py` |
| `TireSpec`, `AxleTireSetup` | `domain/tire_spec.py` |
| `EngineProfile` | `domain/engine_profile.py` |
| `RunMetadata`, `RunCarMetadata` | `recording/run_schema.py` |
| `ReportView` (boundary) | `report/view_model.py` |
| `HistoryRunListEntry`, `StoredHistoryRun` (boundary) | `history/records.py` |

## Scope and context boundaries

- car context: `Car`, `CarSnapshot`, `CarOrderReferenceStatus`,
  `OrderReferenceSpec`, `TireSpec`, `EngineProfile`
- run diagnostic scope: `TestRun`, `Finding`, `DrivingSegment`,
  `CaptureReadiness`, `CaptureReadinessCheck`, `CaptureCapabilities`
- finding scope: `ConfidenceLevel`, `FindingEvidence`, `LocationHotspot`
- capture lifecycle scope: `Run`, `RunStatus`
- internal diagnostics / reconstruction / interpretation support:
  `RunMetadata`, `OrderMatchObservation`
- performance-sensitive raw capture / DSP subsystem: arrays and columns
- boundary representations: `ReportView`, `HistoryRunListEntry`,
  `StoredHistoryRun`, API shapes, persistence shapes, export/render shapes,
  config transport shapes

A `TestRun` is interpreted within its run's car context when it has one; a
run may have no car.

## Invariant enforcement

Domain objects own invariant enforcement at construction/factory boundaries.
Adapters, codecs, and settings stores may sanitize payloads, but they should
feed domain objects rather than duplicating business rules in parallel.

Current examples:

- `Car` normalizes blank names to `Unnamed Car` and rebuilds its
  `OrderReferenceSpec` / aspect state from sanitized settings input.
- `Car` keeps the final-drive axle consistent with its drive layout (front
  for FWD, rear for RWD) and derives the driven axles and whether there is a
  propshaft from the layout, fuel type and final-drive axle
  (`domain/drive_layout.py`) instead of storing them.
- `EngineProfile` (`domain/engine_profile.py`) holds an engine's layout
  (inline, V, flat, W, rotary), cylinder (rotor) count and, for a V or W
  engine, the bank angle when known, and rejects impossible combinations.
  `engine_orders()` maps it through the one rules table
  (`ENGINE_ORDER_RULES`) to the engine orders it excites, each with its roles
  (rotating, firing, imbalance); see docs/order_tracking.md "Engine orders".
  `Car` keeps no engine profile for an EV. A run snapshots it in
  `RunCarMetadata.engine_profile`, and the analysis tests that profile's
  orders.
- A diagnosis whose engine order and a wheel or propshaft order are the same
  peaks in top gear (RPM estimated, no coast-down that decided) names the
  other one in `DiagnosisPayload.alternative` (`source`, `order_code`) and is
  never Strong; see docs/order_tracking.md "Engine order on a road-speed
  order (the hedge)".
- `Finding` rejects out-of-range confidence and cruise-fraction values plus
  non-finite ranking scores.
- `TestRun` requires `top_causes` to be drawn from `findings`.

## Domain graph

```text
TestRun
  contains DrivingSegment*
  contains Finding*

Car
  owns OrderReferenceSpec and CarOrderReferenceStatus
  is copied into a run as CarSnapshot (recording) and RunCarMetadata (persisted)
```

Reasoning chain:

```text
stored run (raw samples stay arrays) -> TestRun -> Finding -> diagnosis -> ReportView
```

## Concept categories

### Core diagnostic aggregates and entities

`TestRun`, `Finding`, `Run`, `Car`, `DrivingSegment`, `LocationHotspot`.

### Domain enums

`VibrationSource`, `FindingKind`, `ConfidenceLevel` (Strong / Moderate / Weak, the only
confidence users see), `DiagnosisVerdict`, `DrivingPhase`, `SpeedSourceKind`,
`RunStatus`.

### Domain value objects of the car context

`TireSpec`, `AxleTireSetup`, `OrderReferenceSpec`, `CarOrderReferenceStatus`,
`EngineProfile`, `CarSnapshot`.

### Domain value objects of a finding

`FindingEvidence`.

### Analysis machinery

Low-level numeric/signal-processing helpers support the model but are not domain concepts. The raw capture / DSP subsystem keeps its
per-sample data as arrays and columns.

### Boundary representations

`ReportView`, `HistoryRunListEntry`, `StoredHistoryRun`, API payloads,
persistence models, export/render shapes and config transport shapes are edge
representations.

## Object ownership rules

- `Car` owns the vehicle context; `OrderReferenceSpec` and
  `CarOrderReferenceStatus` are its value objects.
- `TestRun` owns run-level diagnostic interpretation and conclusion structure.
- `Finding` owns run-level conclusion semantics within a `TestRun`.
- `Run` owns recording lifecycle semantics.
- `DrivingSegment` owns run-level segmented driving behaviour within `TestRun`.
- `RunMetadata` owns the typed persisted run metadata and is distinct from the
  raw metadata JSON in storage.
- `OrderMatchObservation` owns one matched window of a finding.
- Raw sample and DSP representations do not own higher-level diagnostic
  meaning.
- Boundary representations own no diagnostic meaning.

## Domain vs analysis machinery vs boundary representations

- **Domain truth:** `TestRun` -> `Finding`, with the recording lifecycle
  in `Run`, and the vehicle context through
  `Car` -> `OrderReferenceSpec`.
- **Internal typed diagnostics support:** `RunMetadata` and
  `OrderMatchObservation`.
- **Performance-sensitive raw sample / DSP support:** arrays and columns; no
  per-sample typed object.
- **Boundary representations:** transport, storage, export and presentation
  shapes, including `ReportView` and the History records.

In code these are concepts, not import layers: domain truth and most typed
diagnostics support objects live in `apps/server/vibesensor/domain/`
(`RunMetadata` lives with the recording that writes it); the raw sample / DSP
support lives in `dsp/`, `live/`, and `recording/`; boundary shapes live with
the feature that owns them (`summary/` for the persisted analysis summary,
`history/`, `report/`, `web/`). Package import rules are in the import-linter
contract in `apps/server/pyproject.toml`.

## Model ambiguities resolved by this document

- **`Run` vs `TestRun`:** `Run` is the recording's lifecycle; `TestRun` is
  the analysed diagnostic run.
- **`Car` vs `CarSnapshot` vs `RunCarMetadata`:** the saved car, its frozen
  copy while recording, and its copy in the persisted run metadata.
- **`ReportView` vs History records:** `ReportView` words the conclusions for
  the PDF; the History records list and load stored runs. Neither is core
  diagnostic truth.
