# Documentation index

Find the one document you need. Setup commands are in the area READMEs, commands
for checking a change are in [testing.md](testing.md), and what to do with a
misbehaving device is in [operational-runbooks.md](operational-runbooks.md).

## Glossary

| Term | Meaning |
|------|---------|
| sensor | One ESP32 + accelerometer unit. Never a browser or a WebSocket subscriber. |
| `sensor_id` | The sensor's 6-byte MAC address, written as 12 hex characters. |
| run, recording | One capture from Start to Stop, with its samples and analysis. |
| order | A vibration tied to a rotation: T1/T2 once/twice per wheel turn, P1/P2 per propshaft turn, E1/E2 per crankshaft turn ([order_tracking.md](order_tracking.md)). |
| band | The severity band `l0`-`l5` of a vibration strength in dB ([metrics.md](metrics.md)). |
| root side | The root-owned helpers, scripts and systemd units on the Pi, which an app update does not replace. |
| `samples_v2` | The only samples table; the suffix is historical. |

## Set up, build and run

| File | Covers |
|------|--------|
| [../README.md](../README.md) | What VibeSensor is, quick start, deploying to a Pi. |
| [../CONTRIBUTING.md](../CONTRIBUTING.md) | Development workflow and setup troubleshooting. |
| [../apps/server/README.md](../apps/server/README.md) | Backend architecture, deployment, HTTP/WebSocket surface, updates. |
| [../apps/ui/README.md](../apps/ui/README.md) | UI architecture, dev server, contract sync, the live payload. |
| [../firmware/esp/README.md](../firmware/esp/README.md) | ESP32 firmware, flashing, pins, network overrides. |
| [../hardware/README.md](../hardware/README.md) | Bill of materials, wiring, the hotspot QR card. |
| [../infra/pi-image/pi-gen/README.md](../infra/pi-image/pi-gen/README.md) | Building and validating the Pi image. |
| [testing.md](testing.md) | Which command checks which change, test placement, the accuracy benchmark, CI jobs. |
| [runtime_support_matrix.md](runtime_support_matrix.md) | Supported Python and Node versions and where each is pinned. |

## Operate a device

| File | Covers |
|------|--------|
| [operational-runbooks.md](operational-runbooks.md) | Health codes, recovery and maintenance procedures. |
| [configuration_reference.md](configuration_reference.md) | Every YAML config key. |
| [../SECURITY.md](../SECURITY.md) | Trust boundaries, accepted risks, reporting a vulnerability. |

## Product

| File | Covers |
|------|--------|
| [user_journeys.md](user_journeys.md) | Personas, journeys and the principles behind what the app asks and claims. |
| [user_journey_gaps.md](user_journey_gaps.md) | Where the code falls short of the journeys. |
| [design_language.md](design_language.md) | Visual rules for the UI and the PDF. |

## How it works

| File | Covers |
|------|--------|
| [dataflows.md](dataflows.md) | The four main flows on one page: live, recording, raw capture, report. |
| [domain-model.md](domain-model.md) | Domain objects and modelling rules. |
| [protocol.md](protocol.md) | UDP and WebSocket protocol (generated). |
| [intake_buffering.md](intake_buffering.md) | Sample intake, buffers and live processing. |
| [time_alignment.md](time_alignment.md) | Clock sync between sensors and server. |
| [run_lifecycle.md](run_lifecycle.md) | Start, stop, persistence and the post-analysis queue. |
| [history_db_schema.md](history_db_schema.md) | The SQLite history database. |
| [analysis_pipeline.md](analysis_pipeline.md) | Post-stop analysis, step by step. |
| [order_tracking.md](order_tracking.md) | Order references, tolerances, line reads and how an order is told from noise. |
| [metrics.md](metrics.md) | Vibration metrics, units, confidence levels. |
| [report_pipeline.md](report_pipeline.md) | From stored analysis to PDF and History, and where every report value comes from. |
| [car_library_architecture.md](car_library_architecture.md) | The bundled car data: format, rules, sources. |
| [multithreading_performance.md](multithreading_performance.md) | Threads and processes, what the Pi can afford, what was tried. |
| [simulator_realism.md](simulator_realism.md) | Physics, sources and limits of the simulator. |

[../TECHNICAL_DEBT_LOG.md](../TECHNICAL_DEBT_LOG.md) holds the owner decisions
that stand and the technical debt still open.

## For AI agents

Start with [../.github/copilot-instructions.md](../.github/copilot-instructions.md);
it links to the per-area rules in `.github/instructions/`.
[ai/repo-map.md](ai/repo-map.md) says which package owns what, for when searching
does not answer it. The `AGENTS.md` files only point at these.
