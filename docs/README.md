# Documentation Index

The documentation files in the repository and a short description of what
each covers.

## Glossary

One thing has several names in the code. A rename of "sensor" to "sensor" is
planned; until then:

| Term | Meaning |
|------|---------|
| sensor, sensor, sensor node | One ESP32 + accelerometer unit. Never a browser or a WebSocket subscriber. |
| `sensor_id`, MAC, `sensors_by_mac` key | The sensor's 6-byte MAC address, written as 12 hex characters. |
| run, recording | One capture from Start to Stop, with its samples and analysis. |
| strength bucket, band | The severity band `l0`-`l5` of a vibration strength in dB (`docs/metrics.md`). |
| `samples_v2` | The only samples table; the suffix is historical. |

## AI Guidance

Start with `.github/copilot-instructions.md`; it is the AI entry point and
links onward to the scoped instruction files and repo map below.

| File | Description |
|------|-------------|
| `.github/copilot-instructions.md` | AI entry point: guidance stack, repo invariants, validation router, and PR/CI flow. |
| `docs/ai/repo-map.md` | Detailed repo layout, entry points, and module ownership. |
| `.github/instructions/general.instructions.md` | Shared workflow, validation, and execution guardrails for AI work. |
| `.github/instructions/backend.instructions.md` | Backend-specific coding rules and deltas for AI work. |
| `.github/instructions/backend-updates.instructions.md` | Updater-specific backend rules for app, firmware, Wi-Fi, release, A/B venv install/boot-check, and status update paths. |
| `.github/instructions/frontend.instructions.md` | Frontend-specific rules and deltas for AI work. |
| `.github/instructions/firmware.instructions.md` | Firmware-specific rules and validation deltas for `firmware/esp/**`. |
| `.github/instructions/pi-image.instructions.md` | Pi-image-specific rules and validation deltas for `infra/pi-image/**`. |
| `.github/instructions/tests.instructions.md` | Backend test-specific conventions and commands for `apps/server/tests/**`. |
| `AGENTS.md`, `apps/server/AGENTS.md`, `apps/ui/AGENTS.md`, `firmware/esp/AGENTS.md`, `infra/pi-image/AGENTS.md` | Short per-area pointers for agents that read `AGENTS.md`; they defer to the files above. |

## Product & user journeys

| File | Description |
|------|-------------|
| `docs/user_journeys.md` | Personas, end-to-end user journeys (target state), expectation-setting principles, car-library coverage, and the capability matrix. |
| `docs/user_journey_gaps.md` | Living tracker of the gaps between the journeys and the code, with the work packages that close them. |

## Architecture & Design

| File | Description |
|------|-------------|
| `docs/domain-model.md` | Domain object graph, modeling rules, and adapter inventory. |
| `docs/dataflows.md` | Canonical four-flow map for live, recording, raw capture, and report paths. |
| `docs/car_library_architecture.md` | Exact vehicle-configuration rows, legacy picker compatibility, and car-library source-of-truth rules. |
| `docs/analysis_pipeline.md` | Post-stop diagnostics pipeline: steps, modules, and data flow. |
| `docs/order_tracking.md` | Order-reference math, tolerance bands, and order-finding flow. |
| `docs/report_pipeline.md` | Report generation flow from analysis to PDF. |
| `docs/design_language.md` | Visual design decisions for report layout and UI. |
| `docs/anti_alias_characterization.md` | Anti-alias filter characterization data and interpretation notes. |
| `docs/metrics.md` | Vibration metric definitions and unit rules. |
| `docs/metrics_to_report_mapping.md` | How metrics map to report sections. |
| `docs/protocol.md` | UDP and WebSocket protocol details between ESP32 and server. |

## Audits

| File | Description |
|------|-------------|
| `docs/audit/README.md` | 2026-11-29 technical-debt audit by five reviewers: ranked findings and fix workstreams; full reviews in `docs/audit/reviews/`, fix records in `docs/audit/fixes/`. |

## Infrastructure & Operations

| File | Description |
|------|-------------|
| `docs/operational-runbooks.md` | Troubleshooting and operational procedures. |
| `docs/configuration_reference.md` | Runtime config keys, defaults, constraints, and common override examples. |
| `docs/runtime_support_matrix.md` | Canonical Python and Node support policy by environment plus update ownership. |
| `docs/history_db_schema.md` | SQLite history database schema. |
| `docs/run_lifecycle.md` | Recording lifecycle, persistence retries, and post-analysis queue semantics. |
| `docs/intake_buffering.md` | Sample intake, buffering, and live signal-processing flow. |
| `docs/time_alignment.md` | Multi-sensor time alignment approach. |
| `docs/multithreading_performance.md` | Threading model and performance considerations. |

## API & contract quick path

Start with `apps/server/README.md` § "HTTP and WebSocket surface" for the
human-facing route-group overview, schema export commands, and common
HTTP/WebSocket error semantics. Pair it with `apps/ui/README.md` §
"WebSocket contract boundary" for the live payload field guide and
`docs/operational-runbooks.md` for `/api/health` interpretation and stale-live-update debugging.

## Testing

| File | Description |
|------|-------------|
| `docs/testing.md` | Test layout plus backend, frontend, firmware, and Pi-image validation quick paths. |
| `docs/simulator_realism.md` | Physics, sources and limits of the simulator the accuracy benchmark drives. |

## READMEs (setup and orientation)

| File | Description |
|------|-------------|
| `README.md` | Project overview and quickstart. |
| `docs/README.md` | This documentation inventory. |
| `CONTRIBUTING.md` | Development workflow and setup paths. |
| `SECURITY.md` | How to report a vulnerability. |
| `TECHNICAL_DEBT_LOG.md` | Dated log of technical-debt reviews, what was paid, and owner decisions. |
| `apps/server/README.md` | Backend setup, deployment, and CLI usage. |
| `apps/ui/README.md` | Frontend setup and build workflow. |
| `firmware/esp/README.md` | ESP32 firmware setup and flashing. |
| `firmware/esp/HARDENING.md` | Historical log of firmware reliability fixes; not current guidance. |
| `hardware/README.md` | Hardware components and wiring. |
| `infra/pi-image/pi-gen/README.md` | Raspberry Pi image build flow. |

## Data & reference

| File | Description |
|------|-------------|
| `apps/server/vibesensor/data/vehicle_configurations/**/*.json` | Canonical exact vehicle-configuration shard arrays with inline ratio/tire confidence and evidence metadata. |
| `tools/car_library/car_library_validation/data/car_sources/*.json` | Test-only source-document metadata that vehicle-configuration `evidence_refs` resolve against. |
