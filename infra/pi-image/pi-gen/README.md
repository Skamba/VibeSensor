# Raspberry Pi Image Build

Builds a Raspberry Pi OS Lite image (Trixie, armhf) for the Pi 3 A+ with VibeSensor installed.
Flash it, boot it, and the hotspot and server start by themselves.

To use a ready-made image, take the latest weekly one from GitHub Releases and go to
[Flash](#flash).

## Prerequisites

A Linux machine or WSL2 with Docker, about 20 minutes, and the repository on the Linux filesystem
(a Windows-mounted path is much slower):

```bash
sudo apt-get update
sudo apt-get install -y docker.io git qemu-user qemu-user-static rsync xz-utils
```

The UI and the wheel also need the repository's Python and Node versions; `make doctor` checks
them.

`qemu-user` is for pi-gen and `qemu-user-static` for the image validator. Do not install
`qemu-user-binfmt`: it conflicts with `qemu-user-static`.

## Build

```bash
./infra/pi-image/pi-gen/build.sh                     # everything, then validate
BUILD_MODE=app ./infra/pi-image/pi-gen/build.sh      # only the UI and the server wheel
BUILD_MODE=image ./infra/pi-image/pi-gen/build.sh    # only the image, from those artifacts
./infra/pi-image/pi-gen/validate-image.sh [artifact] # check an existing .img, .img.xz or .zip
```

Results are in `infra/pi-image/pi-gen/out/`: the image
(`image_<date>-vibesensor-rpi3a-plus-trixie-lite-vibesensor-lite.zip`), its metadata
(`*.version.txt`) and the app artifacts (`app-artifacts/`).

| Setting | Effect |
|---|---|
| `FAST=1` or `VALIDATE=0` | skip validation; never trust such an image without a normal run |
| `CLEAN=1` | rebuild the Raspberry Pi OS base stages too, instead of reusing the last run's |
| `RASPBIAN_MIRROR=<url>` | use this package mirror instead of the first one that answers |
| `COPY_ARTIFACT_DIR=<dir>` | also copy the image there |
| `SSH_FIRST_BOOT_DEBUG=1` | write SSH diagnostics to `/boot/ssh-debug.txt` at first boot |
| `VS_FIRST_USER_NAME`, `VS_FIRST_USER_PASS` | another user or password |
| `ALLOW_MISSING_BASELINE_FIRMWARE=1` | accept an image without the sensor firmware (offline builds) |
| `PI_GEN_REF=<commit or branch>` | another pi-gen version, see [below](#the-pi-gen-pin-and-its-patches) |

[act](https://github.com/nektos/act) cannot run the image workflow: it needs GitHub's ARM runner.

### When a build fails

1. Rerun only the failed part with `BUILD_MODE=app` or `BUILD_MODE=image`.
2. If only validation failed, rerun `validate-image.sh` on the image.
3. If the pi-gen workspace looks wrong, remove `.cache/pi-gen/` and start again.

## Flash

Write the `.img` (or `.img.xz`/`.zip`) to an SD card with
[Raspberry Pi Imager](https://www.raspberrypi.com/software/), put it in a Pi 3 A+ and switch it on.

| Access | Default |
|---|---|
| Web UI and API | `http://10.4.0.1` (port 80) on the `VibeSensor` hotspot; phones open it by themselves |
| SSH | `pi` / `vibesensor`, also on `10.4.0.1` |

A phone may report "no internet"; it stays connected. The known password is an accepted risk, not a
gap to fix ([SECURITY.md](../../../SECURITY.md#ssh-access-accepted-risk)): SSH is reachable only from
the hotspot or a temporary update uplink, and a known password keeps recovery simple. For key-only
SSH, add your keys while customizing the image.

Send simulated sensors to a Pi:

```bash
vibesensor-sim --count 5 --duration 60 --server-host 10.4.0.1 --server-http-port 80 \
  --speed-kmh 0 --no-interactive --no-auto-server
```

`--speed-kmh 0` sends UDP only. Any other speed first makes an HTTP request, which fails when the
Pi's web server does not answer.

## What is in the image

- **The server** in the first A/B slot, `/opt/VibeSensor/apps/server/.venv/slots/<version>`, with
  `.venv/current` pointing at it, so updates install beside it and can revert.
- **The sensor firmware** from the latest GitHub release (`/var/lib/vibesensor/firmware/baseline`) and
  the offline ESP build tools, so the Pi can flash a sensor before it has ever been online.
- **Bluetooth** packages for OBD-II adapters.
- **A headless boot config**: `gpu_mem=16`, no display driver, no camera. That leaves Linux about
  473 MB instead of 425 MB. To debug with a screen, undo it in `/boot/firmware/config.txt`.

| Unit | Does |
|---|---|
| `vibesensor.service` | the server. It does not wait for the network, because the car has none |
| `vibesensor-hotspot.service` | sets up the access point through NetworkManager |
| `vibesensor-hotspot-self-heal.timer` | repairs the access point, every 2 minutes |
| `vibesensor-privileged.socket` | runs the few commands that need root ([why](../../../docs/operational-runbooks.md#root-runs-only-root-owned-code)) |
| `vibesensor-cloud-init-off.service` | turns cloud-init off after the first boot, which it still provisions for Raspberry Pi Imager; later boots are several seconds faster |

Two settings help after a crash or power cut: the system journal is kept on the card (at most 32 MB,
where Raspberry Pi OS keeps it in RAM), and the hardware watchdog resets a Pi whose kernel hangs for
15 seconds.

SSH host keys are made on the device at first boot, before SSH starts, and are never in the image.

`validate-image.sh` mounts the image and checks all of this, including that root runs nothing the
service user can write.

## How the build works

`build.sh` coordinates; `lib/*.sh` holds the steps and `templates/` the files they copy.

1. Build the UI and the server wheel.
2. Copy them and the stage templates into a pi-gen checkout in `.cache/pi-gen/`.
3. In the image, build a wheelhouse, install the server and move its venv into the first slot. A
   package's own manylinux wheel is preferred over the piwheels build (`prefer_pypi_wheels`): pip 26.3
   and later rank piwheels' builds first, and its granian 2.8.9 hung at import.
4. Run `install_systemd_units.sh`, which installs the root-side helpers, units and stamp.
5. Validate the image.

### The pi-gen pin and its patches

The build uses upstream [pi-gen](https://github.com/RPi-Distro/pi-gen) at the commit in `PI_GEN_REF`
(`lib/common.sh`). It is pinned because the patches match upstream files by exact text, so a change
upstream breaks the build here. To move to a newer one, run
`PI_GEN_REF=master BUILD_MODE=image ./infra/pi-image/pi-gen/build.sh`, fix the patches that no longer
match, and update the pin.

| Patched upstream file | Why |
|---|---|
| `export-image/prerun.sh` | boot partition of 1 GiB: kernel updates overflow the stock 512 MiB during the build |
| `build-docker.sh` | ARM hosts use the native `debian:trixie` image, because they cannot resolve `i386/debian:trixie` |
| `stage0/files/raspberrypi.gpg` | a current keyring: upstream's still has SHA-1 signatures, which Trixie rejects |

## Weekly image

[`weekly-pi-image.yml`](../../../.github/workflows/weekly-pi-image.yml) runs the same `build.sh` every
Monday on a native ARM runner and publishes the image, its checksum and metadata, replacing last
week's. It publishes only from a `main` commit whose CI run was green; otherwise last week's image
stays. A manual run only uploads a workflow artifact, unless you set `publish`.
