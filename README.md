# VibeSensor

Portable, offline car vibration diagnostics using a Raspberry Pi and wireless accelerometer nodes.

## What Is VibeSensor?

VibeSensor is an end-to-end system that detects and localizes vehicle vibration issues — wheel imbalance, driveshaft rumble, engine harmonics — using low-cost hardware you can mount anywhere on a car. A Raspberry Pi runs as a standalone Wi-Fi access point, receives 800 Hz accelerometer streams from multiple ESP32 sensor nodes over UDP, performs real-time FFT analysis with automotive order tracking, and serves a mobile-friendly dashboard accessible from any phone or tablet. After a drive, it generates a professional PDF diagnostic report with findings, heatmaps, and evidence charts.

No internet connection required. No cloud. Everything runs locally on the Pi.

## Key Features

**Sensing & Analysis**
- Multi-sensor 3-axis accelerometer monitoring at 800 Hz (ADXL345)
- Real-time FFT spectrum with peak detection and noise floor estimation
- Automotive order tracking — wheel, driveshaft, and engine frequency bands
- Speed-adaptive analysis using GPS or manual speed input
- Configurable car profiles (tire specs, gear ratios, drive ratios)

**Dashboard**
- Live spectrum chart, car heatmap, and vibration event log
- Multi-sensor overview with identify-blink for physical location
- Recording controls with automatic silence detection
- Run history with per-run insights and PDF export
- Car settings wizard with vehicle library
- English and Dutch language support

**Deployment**
- Offline Wi-Fi access point with a watchdog that brings the hotspot back up
- Two deployment paths: manual install or prebuilt SD card image
- Docker Compose for desktop development and testing
- systemd services for automatic startup

**Developer Experience**
- Hardware simulator for full-stack testing without physical sensors
- Extensive pytest suite with CI integration
- Vitest unit suite plus Playwright smoke tests for the critical UI journeys
- Ruff lint + Ruff format for backend/tooling Python, plus UI linting and TypeScript type checking enforced in CI
- Custom binary UDP protocol with sequence-based loss detection

## Units

See [docs/metrics.md](docs/metrics.md) for the unit rules and
vibration-metric definitions used throughout the repo.

## System Architecture

```
  ┌──────────────┐      UDP 9000 (data)       ┌──────────────────┐
  │  ESP32 + ────│──────────────────────────►  │  Raspberry Pi    │
  │  ADXL345     │      UDP 9001 (control)     │                  │
  │  sensor node │  ◄──────────────────────────│  FastAPI server  │
  └──────────────┘                             │  + FFT engine    │
                                               │  + report gen    │
                                               └────────┬─────────┘
                                                        │
        ┌───────────┐    HTTP (default 80; dev 8000) + WebSocket  ────────┘
        │  Phone /  │◄──────────────────────────────────
        │  Tablet   │   (live spectrum, controls, PDF)
        └───────────┘
```

Sensors connect to the Pi's Wi-Fi AP, stream accelerometer data via UDP, and the Pi pushes processed spectra and diagnostics to the browser over WebSocket. The phone just needs a browser — no app install.

## Repository Layout

```
apps/
  server/      Python backend (FastAPI + signal processing + reports)
  ui/          TypeScript/Vite frontend dashboard
firmware/
  esp/         ESP32 firmware (PlatformIO, C++)
infra/
  pi-image/    Raspberry Pi image build pipeline
docs/          Protocol spec, run schema, design language
hardware/      Bill of materials, wiring reference and the hotspot QR card
tools/         Utilities (config checks, tests, support scripts)
artifacts/     Build/runtime artifacts (non-source)
```

`apps/server/`, `apps/ui/`, `firmware/esp/`, `hardware/` and `infra/pi-image/pi-gen/` each have a README with setup instructions and details.

## Docs Index

See [docs/README.md](docs/README.md) for the complete documentation index.
For HTTP/WebSocket developer references, start with
[apps/server/README.md#http-and-websocket-surface](apps/server/README.md#http-and-websocket-surface)
and
[apps/ui/README.md#websocket-contract-boundary](apps/ui/README.md#websocket-contract-boundary),
then use the docs index for the broader map.
For supported Python and Node policy by environment, use
[docs/runtime_support_matrix.md](docs/runtime_support_matrix.md).

## Prerequisites

- The Python and Node versions from
  [docs/runtime_support_matrix.md](docs/runtime_support_matrix.md) for the
  workflow path you're using. Native dev and local CI reproduction follow
  [`.python-version`](.python-version) and [`.nvmrc`](.nvmrc).
- Docker plus Docker Compose for the Docker quick-start and Docker dev mode
- PlatformIO `6.x` only when you are working on firmware

Run `make doctor` after cloning to validate the pinned toolchain and see which
workflow paths are available on your machine. Run bare `make` to list the
supported repo commands. Use `make format` as the only supported Python
formatter for backend and tooling files.

Cleanup levels are explicit: `make clean` removes fast regenerated build, test
cache, and static UI outputs; `make pristine` also removes
ignored local generated/cache/runtime outputs such as `.venv`, UI
`node_modules`, Pi image outputs, artifacts, and tmp dirs while preserving local
secret files. Run `make setup` after `make pristine` to restore the native dev
checkout.

## Quick Start

### Docker (quick product check)

```bash
git clone https://github.com/Skamba/VibeSensor.git
cd VibeSensor
docker compose up --build
```

In another terminal, start the simulator:

```bash
pip install -c apps/server/constraints.txt -e "./apps/server[dev]"
vibesensor-sim --count 5 --server-host 127.0.0.1
```

Open http://localhost:8000.

Backend logs use stdlib `logging` formatters (`vibesensor/common/structured_logging.py`):
`docker compose logs` shows human-readable lines with `key=value` fields, and the
optional `logging.app_log_path` file captures the same events as JSON for
request/run correlation.

If you want source-mounted hot-reload instead of a production-style container
build, use the Docker dev mode below.

### Docker dev mode (source-mounted hot reload)

```bash
git clone https://github.com/Skamba/VibeSensor.git
cd VibeSensor
make dev
```

Open http://127.0.0.1:5173 for the Vite dev server with HMR. The backend keeps
running on http://127.0.0.1:8000 with `vibesensor-server --reload`, so Granian
reloads Python changes without rebuilding the image.

`make dev` wraps `docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build`.
The UI container now reuses the `node_modules` volume unless `apps/ui/package-lock.json`
changes, it follows the supported Node line from [`.nvmrc`](.nvmrc), and it fails
fast if the generated frontend contracts are stale.

### Native Python + Vite (recommended for backend or UI iteration)

Use the native-dev Python from
[docs/runtime_support_matrix.md](docs/runtime_support_matrix.md) before creating
the virtualenv:

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -c apps/server/constraints.txt -e "./apps/server[dev]"
(cd apps/ui && node ../../tools/ui/ensure_ui_bootstrap.mjs)
vibesensor-server --reload --config apps/server/config.dev.yaml
```

The backend uses an editable install from `apps/server/pyproject.toml` so
commands like `vibesensor-server` and `vibesensor-sim` stay tied to your working
tree. A local virtualenv created from the matrix-supported native-dev Python is
the recommended path before you run the install above, and `make setup` will
create or refresh that `.venv` for you automatically.
On Linux, Docker, and Raspberry Pi runtimes, `vibesensor-server` runs the
backend through Granian with the canonical `uvloop` event loop. Unsupported
non-Linux local development falls back to Granian on the default asyncio loop.

In another terminal:

```bash
npm --prefix apps/ui run dev
vibesensor-sim --count 5 --server-host 127.0.0.1 --no-auto-server
```

Open http://localhost:5173 for HMR-backed development. The Vite dev server now
proxies `/api`, `/ws`, and `/static` to the backend on `:8000`. If you prefer a
static UI build instead of the dev server, run `python tools/build_ui_static.py`
and skip `npm --prefix apps/ui run dev`, then open http://localhost:8000.

Use [CONTRIBUTING.md](CONTRIBUTING.md) for the full validation, CI reproduction,
developer troubleshooting, and workflow guidance.

The simulator supports interactive commands — type `help` to see options like
`list`, `set <sensor> profile <name>`, `pulse`, `pause`, `resume`.

It also ships with scripted multi-phase runs via `--scenario`, including
acceleration/deceleration sweeps and temporary vibration windows. Example:

```bash
vibesensor-sim --count 5 --server-host 127.0.0.1 --scenario accel-front-left-surge
```

Run `vibesensor-sim --help` to see the full scripted scenario list. The
`guided-wheel-coastdown`, `guided-engine-coastdown` and `guided-brake-stops`
scenarios also mark the guided test-drive steps on the server, as the Live page
does.

Simulated sensors follow the firmware protocol (HELLO_ACK handshake, clock
sync, sample-clock `t0_us`), so recordings are raw-backed like real hardware.
Clock sync is applied 2–4 s after a sensor connects; chunks sent before
that are left out of the raw capture, so a recording started earlier is
raw-backed from each sensor's first synced chunk. Wheel, driveshaft, and engine order tones follow the server's active
car (tire size, final drive, gear); pass `--no-car-sync` to keep the default
car profile. Each scenario injects only its fault's order tones (with weaker
transfer to nearby sensors); every other sensor carries broadband road noise
and impacts, so `road-fixed` and `pothole-recovery-loop` are truly fault-free.

## Deploying to Raspberry Pi

Both deployment modes target Raspberry Pi 3 A+ with Trixie Lite.

### Mode A: Manual install

Flash official Raspberry Pi OS Lite (Trixie), then on the Pi:

```bash
sudo apt-get update && sudo apt-get install -y git
git clone https://github.com/Skamba/VibeSensor.git
cd VibeSensor
sudo ./apps/server/scripts/install_pi.sh
```

`install_pi.sh` also enables the hotspot (`vibesensor-hotspot.service`) and
installs the root-side helpers into `/usr/local/lib/vibesensor`; see
[Root runs only root-owned code](docs/operational-runbooks.md#root-runs-only-root-owned-code).

`install_pi.sh` validates the Pi's `python3` before creating the virtualenv and
fails fast when the interpreter is below the supported manual-install floor. See
[docs/runtime_support_matrix.md](docs/runtime_support_matrix.md) for the current
policy.

See [apps/server/README.md](apps/server/README.md) for configuration and uplink-update details.

### Mode B: Prebuilt image

Build on a Linux machine with Docker:

```bash
sudo apt-get update && sudo apt-get install -y docker.io qemu-user qemu-user-static rsync xz-utils
./infra/pi-image/pi-gen/build.sh
```

Flash the output image from `infra/pi-image/pi-gen/out/` and boot — no manual steps needed.

If you just need a ready-made artifact instead of building locally, GitHub
Releases also carries the latest automated weekly Pi image snapshot once the
weekly image workflow has run. The workflow rotates a single weekly Pi-image
prerelease, so Releases shows only the newest snapshot.

See [infra/pi-image/pi-gen/README.md](infra/pi-image/pi-gen/README.md) for details.

### Verification

Connect a phone to the `VibeSensor` Wi-Fi (the default config uses
an open AP with empty PSK). The hotspot answers the phone's connectivity check
as a captive portal, so the phone offers to "sign in" and opens the UI; if it
does not, open http://10.4.0.1. Sensor nodes should appear within seconds.
The printable [hotspot card](hardware/README.md#hotspot-card) carries both as
QR codes.

> Default AP credentials are for prototype use only. Change SSID/PSK before
> real-world deployment.

For post-install config tuning, service management, and field troubleshooting,
use [apps/server/README.md](apps/server/README.md),
[docs/configuration_reference.md](docs/configuration_reference.md), and
[docs/operational-runbooks.md](docs/operational-runbooks.md).

## ESP Sensor Setup

```bash
cd firmware/esp
pio run -t upload
pio device monitor
```

Defaults match the Pi hotspot out of the box. See [firmware/esp/README.md](firmware/esp/README.md)
for network overrides and pin configuration.

## Protocol Summary

UDP datagrams between ESP32 nodes and the Pi:

| Type | ID | Purpose |
|------|----|---------|
| HELLO | 1 | Client identity, name, firmware version, control port, sample rate, frame size, dropped-frame count, capabilities |
| DATA | 2 | Accelerometer sample frames with sequence numbers |
| CMD | 3 | Server → client command (identify blink, clock sync) |
| ACK | 4 | Command acknowledgment |
| DATA_ACK | 5 | Data receipt acknowledgment |
| HELLO_ACK | 6 | Server → client reply to HELLO; the sensor sends no DATA before it |

All multi-byte fields are little-endian. Loss detection uses sequence gaps.
Full field layout: [docs/protocol.md](docs/protocol.md).

## Development

See [CONTRIBUTING.md](CONTRIBUTING.md) for the full validation workflow
(lint, type checking, test suites, and CI job reproduction).

Run bare `make` to see the repo command menu, and use `make doctor` before your
first bootstrap if you want a quick prerequisite check.

Tests are organized in feature-based subdirectories under `apps/server/tests/`
mirroring source modules. See [docs/testing.md](docs/testing.md) for the full
layout, mapping rules, and how to add new tests.

## Reports

Download a run's PDF report from the History page (English or Dutch), or render
it from a stored run on the command line:

```bash
vibesensor-report path/to/history.db <run_id> --lang nl --output report.pdf
```

Page 1 is for the owner (verdict, one confidence level, what to do next, how to
check the fix); page 2 is for the workshop (test conditions, order worksheet,
amplitudes in mg, spectrum, shop request). Missing tire size or RPM limits the
order labels and is stated as "not testable" rather than guessed. See
[docs/report_pipeline.md](docs/report_pipeline.md). Synthetic analysis
scenarios live in `apps/server/tests/test_support/`.

## Troubleshooting

- **Phone says "No internet"** — expected for offline AP; stay connected (choose
  "keep connection" / "use without internet") and open http://10.4.0.1
- **No clients visible** — verify ESP joined SSID, Pi UDP ports 9000/9001 open,
  server bound on 0.0.0.0:80 (or 8000 in dev)
- **High dropped frames** — reduce Wi-Fi contention, keep ESP close to Pi,
  check AP channel
- **Need backend log correlation** — use `docker compose logs` for live
  structured console output, or match the `X-Request-ID` response header
  against the JSON file log configured by `logging.app_log_path`
- **Hotspot has no DHCP leases** — `sudo systemctl restart vibesensor-hotspot.service`
- **Need config details** — check [apps/server/README.md](apps/server/README.md)
  and [firmware/esp/README.md](firmware/esp/README.md) for AP/firmware settings

## Developer Safeguards

`make setup` enables the versioned local hooks automatically. If you skipped
that bootstrap flow or want to re-enable them manually, run:

```bash
git config core.hooksPath .githooks
```

Current behavior:

- Hooks are safe to enable in normal development.
- The pre-commit and pre-push hooks run [gitleaks](https://github.com/gitleaks/gitleaks)
  when it is installed and otherwise print a warning and skip the scan; see
  [CONTRIBUTING.md](CONTRIBUTING.md#hooks-and-local-safeguards).
- Use [CONTRIBUTING.md](CONTRIBUTING.md) for the supported local validation and CI reproduction workflow.

## License

VibeSensor is not currently distributed under an open-source license. See
[LICENSE](LICENSE) for the explicit reuse notice.
