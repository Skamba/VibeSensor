# VibeSensor

Portable, offline car vibration diagnostics with a Raspberry Pi and wireless
accelerometers.

VibeSensor finds what makes a car vibrate and where: a wheel or tire, the
driveline, the engine or the brakes. ESP32 sensors mounted around the car stream
800 Hz accelerometer data over the Pi's own Wi-Fi hotspot. The Pi computes live
spectra, records the drive, and matches the vibration against the rotation speeds
of the wheels, propshaft and engine (order tracking). Afterwards it gives a
verdict in the browser and as a PDF: page 1 for the owner, page 2 for the
workshop. It needs no internet, cloud or app: any phone with a browser will do.

- Live spectrum, sensor placement with identify-blink, and a readiness check
  before recording; an optional guided test drive.
- Speed from GPS, a Bluetooth OBD-II adapter, or typed in by hand.
- Car wizard with a bundled Audi and BMW library (tires, gear and final-drive ratios).
- Run history with diagnosis and PDF export, in English and Dutch.
- App and sensor firmware updates from the UI, with automatic revert of an app
  version that does not work.
- A simulator that drives the whole system without hardware.

```
  ESP32 + ADXL345          Raspberry Pi                    phone / tablet
  ┌─────────────┐  UDP 9000 (data)    ┌────────────────┐  HTTP 80 + WebSocket
  │   sensor    │ ──────────────────► │ FastAPI server │ ◄──────────────────►  browser
  │             │ ◄─────────────────► │ FFT, analysis, │   (dev: port 8000)
  └─────────────┘  UDP 9001 (control) │ reports        │
                                      └────────────────┘
```

## Repository layout

```
apps/server/     Python backend: ingest, signal processing, analysis, reports, simulator
apps/ui/         TypeScript/Vite dashboard (Preact)
firmware/esp/    ESP32 firmware (PlatformIO, C++)
infra/pi-image/  Raspberry Pi image build
hardware/        Bill of materials, wiring, the hotspot QR card
tools/           Developer, contract, release and car-library tools
docs/            Documentation; docs/README.md is the index
```

**[docs/README.md](docs/README.md) says which document answers which question.**

## Quick start

`make` lists every command and `make doctor` checks your tools. Python and Node
versions: [docs/runtime_support_matrix.md](docs/runtime_support_matrix.md).

### Docker (quick product check)

```bash
git clone https://github.com/Skamba/VibeSensor.git
cd VibeSensor
docker compose up --build
```

Open http://localhost:8000 and start the [simulator](#simulator) from a native
checkout.

### Docker dev mode (source-mounted hot reload)

```bash
make dev
```

Open http://127.0.0.1:5173 (Vite with HMR); the backend on
http://127.0.0.1:8000 reloads on Python changes.

### Native Python + Vite (recommended for backend or UI iteration)

```bash
make setup                    # .venv, UI node_modules, git hooks
. .venv/bin/activate
vibesensor-server --reload --config apps/server/config.dev.yaml
```

and in another terminal:

```bash
npm --prefix apps/ui run dev  # http://localhost:5173, proxies to the server on :8000
```

To have the server serve a built UI on http://localhost:8000 instead of running
Vite, run `python tools/build_ui_static.py`.

### Simulator

```bash
vibesensor-sim --count 5 --server-host 127.0.0.1
```

- It starts a local server when none is running; `--no-auto-server` turns that
  off. Type `help` for the interactive commands.
- `--scenario <name>` runs a scripted drive, for example
  `--scenario accel-front-left-surge`; `--help` lists them all.
  `guided-wheel-coastdown`, `guided-engine-coastdown` and `guided-brake-stops`
  also mark the guided test-drive steps, as the Live page does.
- Tones follow the server's active car (tire size, final drive, gear);
  `--no-car-sync` keeps the default car. A scenario injects only its own fault,
  so `road-fixed` and `pothole-recovery-loop` are fault-free.
- The simulator speaks the firmware protocol, clock sync included. Sync takes
  2-4 s after a sensor connects, and the raw capture starts at each sensor's
  first synced chunk.

[docs/simulator_realism.md](docs/simulator_realism.md) describes its physics.

## Deploying to a Raspberry Pi

Both paths target a Raspberry Pi 3 A+ with Raspberry Pi OS Lite (Trixie).

**Prebuilt image.** GitHub Releases carries the newest weekly image as a
prerelease; flash it and boot. To build one yourself on Linux with Docker, see
[infra/pi-image/pi-gen/README.md](infra/pi-image/pi-gen/README.md).

**Manual install.** Flash Raspberry Pi OS Lite (Trixie), then on the Pi:

```bash
sudo apt-get update && sudo apt-get install -y git
git clone https://github.com/Skamba/VibeSensor.git
cd VibeSensor
sudo ./apps/server/scripts/install_pi.sh
```

This installs the server, the hotspot and the root-owned helpers
([why they are separate](docs/operational-runbooks.md#root-runs-only-root-owned-code)).

**Check it.** Join the `VibeSensor` Wi-Fi with a phone. It should offer to "sign
in" and open the UI; if not, open http://10.4.0.1. Sensors appear within seconds.
The printable [hotspot card](hardware/README.md#hotspot-card) has both as QR codes.

> The default hotspot is open (no password). Set `ap.ssid` and `ap.psk` before real
> use, then re-flash the sensors: see
> [docs/configuration_reference.md](docs/configuration_reference.md#ap).

**Sensors.** Flash them from *Settings → Advanced → ESP Flash*, or with
PlatformIO (`cd firmware/esp && pio run -t upload`). The defaults match the Pi's
hotspot; see [firmware/esp/README.md](firmware/esp/README.md).

## Reports

Download a run's PDF from the History page, or render it from a stored run:

```bash
vibesensor-report path/to/history.db <run_id> --lang nl --output report.pdf
```

## Troubleshooting

- **Phone says "No internet"**: expected; choose "keep connection" and open
  http://10.4.0.1.
- **No sensors visible**: check that the sensors joined the hotspot, and that the
  server is up and listening on UDP 9000 and 9001.
- **High dropped frames**: keep the sensors close to the Pi and reduce other
  Wi-Fi traffic.
- **Hotspot gone or handing out no addresses**:
  `sudo systemctl restart vibesensor-hotspot.service`.
- **Finding a request in the log**: match its `X-Request-ID` response header
  against the JSON log at `storage.app_log_path`.

Everything else: [docs/operational-runbooks.md](docs/operational-runbooks.md).

## Development

[CONTRIBUTING.md](CONTRIBUTING.md) covers the workflow and
[docs/testing.md](docs/testing.md) the checks.

## License

VibeSensor is not distributed under an open-source license. See
[LICENSE](LICENSE) for the reuse notice.
