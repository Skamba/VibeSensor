# ESP32 Firmware

PlatformIO firmware for the M5Stack ATOM Lite (ESP32-PICO) that reads an
ADXL345 accelerometer at 800 Hz and streams 100 ms sample frames to the Pi
server over UDP. The default build target stays on the ATOM Lite, and the repo
also carries an experimental ESP32-C3 compile-only environment to catch
board-specific assumptions earlier.

## Features

- Wi-Fi station mode to Pi AP (`VibeSensor`)
- HELLO + DATA protocol packets
- Buffered frame queue to reduce sample loss during short Wi-Fi stalls
- UDP command listener for identify blink with ACK response
- Identify command blinks only the single onboard RGB LED on ATOM Lite
- ADXL345 I2C driver at 800 Hz with error-checked initialisation
- Dedicated high-priority sampling task owns `Wire` and ADXL345 access, drains
  the sensor FIFO on a dithered poll interval, stamps every sample on the ESP
  clock and resamples onto an exact 800 Hz grid (see "Sample timing" below)
- FIFO overflows are counted, with the samples they lost, and start a new frame
- The task watchdog (15 s) covers both the loop task and the sampling task: a
  sensor that stops sampling resets itself instead of staying connected
  without data
- Bounded sample handoff queue decouples sensor acquisition from Wi-Fi, ACK, LED,
  and status/reporting work in the main loop
- No synthetic vibration injection in production builds

Authoritative protocol and port contract: `docs/protocol.md`
(generated from the server's wire layouts).

## Project Structure

```
firmware/esp/
├── src/
│   ├── main.cpp              Startup and the order the loop task services things
│   ├── runtime_config.h      Runtime constants and their compile-time checks
│   ├── runtime_status.*      Counters, error codes, the periodic status line
│   ├── runtime_queue.*       Frames: built from samples, queued until acknowledged
│   ├── runtime_sampling.*    Sampling task: FIFO drain, retries, re-init, and the
│   │                         handoff of its samples to the loop task
│   ├── runtime_transport.*   HELLO, DATA, commands and ACKs over UDP
│   ├── runtime_wifi.*        Wi-Fi credentials, scan, connect and retry
│   └── runtime_led.*         Identify blink on the onboard RGB LED
├── lib/
│   ├── adxl345/              I2C driver for ADXL345 accelerometer
│   ├── sample_timing/        Sample clock, resampler, poll dither (host-tested)
│   └── vibesensor_proto/     Protocol packet builder
├── include/
│   ├── vibesensor_network.local.example.h   Network override template
│   └── vibesensor_network.local.h           Local overrides (gitignored)
└── platformio.ini            PlatformIO build config
```

The sampling task alone uses `Wire` and the ADXL345; the loop task does the rest.

## Error Handling

- **I2C init**: every register write in `ADXL345::begin()` is checked. If one
  fails the sensor stays unused and is re-initialised every
  `kSensorReinitCooldownMs`; no sample is ever held or made up.
- **I2C reads**: a failed FIFO drain is retried once at once, then once more after
  a bus recovery. Only after `kSensorReinitErrorThreshold` failed polls in a row,
  or when another device id answers, is the sensor re-initialised. Recovery and
  re-init restart the I2C driver with `Wire.end()` then `Wire.begin()`: the
  core's `begin()` on a started bus does nothing.
- **Sensor not sampling**: a sensor that answers I2C but makes no sample for
  `kSensorNoDataTimeoutUs` (max(250 ms, 10 sample periods)) is re-initialised
  (`nodata` in the status line). This is an ADXL345 that browned out on its
  own: it comes back in standby with an empty FIFO and no I2C error.
- **Partial FIFO progress**: samples read before a burst-read failure are kept.
- **FIFO overflow**: a poll that finds the 32-entry FIFO full counts an
  overflow; if the sample clock then sees samples missing they are counted as
  lost (`lost`/`resync` in the status line) and the next frame starts after
  the gap, so `t0_us` stays true. A full FIFO resyncs the clock once it is
  more than one sample period off, so every loss of two or more samples is
  counted (to within one sample).
- **Wi-Fi**: Automatic reconnect with exponential backoff: 4 s
  (`kWifiRetryIntervalMs`), 8 s, then the 10 s cap, each +/-12.5 %.
- **Watchdog**: the loop task and the sampling task are both in the task watchdog
  (15 s; reset reason `task_wdt` in the boot log). The sampling task feeds it only
  on polls its timer starts, so both a hung I2C transaction and a dead timer
  reset the sensor. It waits at most 250 ms for the timer, then polls and re-arms
  it anyway. If the task or its timer cannot be created, the sensor restarts
  after 2 s.

## Status line

Every 10 s the serial log gets one line,
`status wifi=... q=size/capacity drop={...} tx_fail={...} sensor={...} wifi_retry={...} sync={...} parse={...} last_error=code@ms`:

- `drop`: frames dropped because the queue was full, the frame was too old, or its
  retransmits ran out
- `tx_fail`: DATA packets that failed to pack, begin or send
- `sensor.err`: polls that failed after every retry, of which `stat` / `data`
  failed on the FIFO status / data registers
- `sensor.ovf`: polls that found the ADXL345 FIFO full (one at boot is normal: the
  FIFO fills before the first poll)
- `sensor.lost`: samples lost to FIFO overflows, as measured by the sample clock
- `sensor.resync`: sample-clock restarts (each starts a new frame)
- `sensor.bus` / `sensor.reinit`: successful / attempted bus recoveries and
  re-initialisations
- `sensor.nodata`: re-initialisations because the sensor made no sample
- `sensor.handoff`: samples dropped because the handoff queue was full; `sq` is
  its fill after the last sample, and its capacity
- `sensor.fifo`: FIFO entries found by the latest poll
- `sensor.read` / `sensor.samples`: samples read from the sensor / resampled
  samples produced (800 per second)
- `sensor.rate_mhz`: the sensor's own sample rate as the clock tracks it (mHz)
- `sensor.clk_err_us`: latest FIFO-depth timing estimate minus the clock
- `wifi_retry`: reconnect attempts, and failed connects at boot
- `parse`: invalid commands / DATA_ACKs
- `last_error`: the latest error; `ErrorCode` in `src/runtime_status.h` lists the
  codes, `0` means none yet

## Build and Flash

Default ATOM Lite build and flash path:

```bash
cd firmware/esp
pio run -e m5stack_atom -t upload
pio device monitor
```

Experimental ESP32-C3 compile coverage:

```bash
cd firmware/esp
pio run -e esp32-c3-devkitm-1
```

The ESP32-C3 environment is compile coverage only for now. It keeps the current
runtime defaults from `src/runtime_config.h`, which still assume the ATOM Lite
LED and ADXL345 pin mapping. Override those settings before treating a C3 build
as real hardware support.

`include/vibesensor_contracts.h` (the UDP ports) and the native tests' protocol
fixtures are generated from the server by
`tools/firmware/generate_protocol_contract_fixtures.py`; do not edit them by
hand. CI firmware parity checks both and runs the native tests:

```bash
python tools/firmware/generate_protocol_contract_fixtures.py --check
cd firmware/esp
pio test -e native
```

The native tests include the firmware sources they exercise by path and run
them on the host against the seams in `test/native_support/`. `test_adxl345`
runs the real ADXL345 driver (`lib/adxl345/adxl345.cpp`) against the fake I2C
bus in `native_support/Wire.h`: the init register writes, the FIFO entry count
and the sample byte order. `test_runtime_sampling` replaces the driver with a
stub to test the sampling task's logic. `src/main.cpp` is covered only by
`pio run`.

The seams copy the pinned Arduino-ESP32 core where the firmware depends on
its exact behaviour; each quotes the core lines it mirrors. `WiFiUdp.h` keeps
a datagram's unread bytes (the core's `parsePacket()` reports nothing new until
they are read or `clear()`ed) and sends a packet over 1460 bytes as several
datagrams; `Esp.h` returns `getEfuseMac()` with the MAC in memory order (first
octet in the low byte); `Wire.h` ignores `begin()` on a started bus, defers
`endTransmission(false)` to the following `requestFrom()` (where a NACK shows
as 0 bytes read) and reads all or nothing. Keep them faithful when the core is
upgraded.

## Firmware version

Every firmware env stamps a build identity at compile time and sends it as the
HELLO `firmware_version` (at most 32 bytes). The PlatformIO post script
`tools/firmware/firmware_build_version.py` defines `VIBESENSOR_FIRMWARE_VERSION`
as `fw-<date>+<digest>`, e.g. `fw-20261004.1803+0967e5236416`:

- `<digest>`: 12 hex characters of a SHA-256 over the build inputs:
  `platformio.ini` (platform, libraries, flags) and every file under `src/`,
  `lib/` and `include/` (including a local `vibesensor_network.local.h`).
  Equal digests mean the same firmware.
- `<date>`: the UTC committer date (`YYYYMMDD.HHMM`) of the newest commit that
  touched those inputs, so a later identity is newer firmware. A build without
  git history reports `00000000.0000`.

Nothing else feeds in. A server release that leaves the firmware alone ships the
same identity, so its sensors stay up to date. A local build with uncommitted
changes keeps the date and gets a new digest. Builds that skip the script, such
as the native tests, report `0.0.0-dev`.

`src/runtime_config.h` also embeds `VIBESENSOR_FIRMWARE_VERSION=<identity>` in
the image. `tools/release/main_release.py` reads that marker from each
`firmware.bin` and records it as the environment's `firmware_version` in
`flash.json`, so the bundle on the Pi names exactly what the flashed sensor
reports. The server compares the two (`apps/server/vibesensor/domain/sensor_firmware.py`)
and reports `firmware_status`:

- `current`: same identity, or the same digest with another date;
- `outdated`: an older date, or firmware from before build identities (the
  server-release stamp `2026.10.4.36+<commit>`, `0.0.0-dev+<commit>` or
  `esp32-atom-0.1`);
- `unknown`: a newer date or an uncommitted local build, a bundle without an
  identity, or no HELLO yet.

Sensors can only be updated over USB from *Settings → Advanced → ESP Flash*.

## Configure

Default network target already matches the Pi hotspot configuration:

- SSID `VibeSensor`
- PSK empty (open test AP)
- Server IP `10.4.0.1`
- UDP ports `9000/9001`

At boot the firmware loads the hotspot SSID/PSK from NVS (Preferences
namespace `vs_wifi`, keys `ssid` and `psk`; a stored SSID without `psk` means an
open hotspot) and falls back to the compile-time values below when NVS holds
none (`load_wifi_credentials` in `src/runtime_wifi.cpp`). The Pi flasher
(*Settings → Advanced → ESP Flash*) erases the chip and writes an NVS image built from the
Pi's current `ap.ssid` / `ap.psk`
(`apps/server/vibesensor/updates/firmware/sensor_wifi_nvs.py`), so a sensor
flashed from the Pi always joins that Pi's hotspot. `pio run -t upload` does not
erase NVS: a sensor once flashed from a Pi keeps those stored credentials over
the compile-time ones until you run `pio run -t erase`.

For canonical message IDs, per-packet field layouts and port values, use
`docs/protocol.md`.

Optional override via local file (recommended for non-default networks):

1. Copy `include/vibesensor_network.local.example.h` to `include/vibesensor_network.local.h`
2. Edit:
  - `VIBESENSOR_WIFI_SSID`
  - `VIBESENSOR_WIFI_PSK`
  - `VIBESENSOR_SERVER_IP_OCTETS`
3. Build and flash again

`include/vibesensor_network.local.h` is gitignored; do not commit secrets.

The firmware has no on-device provisioning flow: credentials come from the Pi
flasher's NVS image or the build-time defaults, never from the sensor at
runtime. The offline-first Pi hotspot remains the deployment authority.

Shared ESP32 build settings live in the `env:firmware_esp32` base environment
inside `platformio.ini`. Board-specific environments extend that base and pin
third-party firmware libraries through PlatformIO registry dependencies, including
`adafruit/Adafruit NeoPixel@1.15.5`.

## Platform upgrades

The firmware builds on Arduino-ESP32 3.3.12 (ESP-IDF 5.5) through the community
[pioarduino](https://github.com/pioarduino/platform-espressif32) platform, pinned
to one release zip in `platformio.ini`. The official `platformio/espressif32`
platform stops at Arduino-ESP32 2.0.17.

Dependabot cannot track a URL platform, so check for a newer stable release when
you bump the other dependencies:

```bash
curl -s https://api.github.com/repos/pioarduino/platform-espressif32/releases/latest | grep tag_name
```

`releases/latest` skips pre-releases (the `-RC` builds); stay on stable releases.
To upgrade, change the release tag in the `platform` URL, then run
`pio test -e native` and `pio run -e m5stack_atom -e esp32-c3-devkitm-1`, and
check Espressif's Arduino-ESP32 migration notes for the new core. A new
pioarduino release changes the CI PlatformIO cache key, so the first CI run
downloads the toolchain again.

Build output per environment in `.pio/build/<env>/`: `bootloader.bin` (0x1000 on
ESP32, 0x0 on ESP32-C3), `partitions.bin` (0x8000), `firmware.bin` (the app,
0x10000 with the default partition table) and `firmware.factory.bin` (all of them
merged; not shipped). The release workflow ships the first three plus
`flash.json`, which `tools/release/main_release.py` derives from the build:

- each env's `chip` (the esptool `--chip` name) comes from the chip ID in the
  `firmware.bin` image header;
- bootloader and partition-table offsets come from PlatformIO's flash images
  (`pio project metadata`), the same offsets `pio run -t upload` uses;
- the app offset comes from the built partition table (factory app, else `ota_0`).

Environments are listed alphabetically. The Pi flasher (*Settings → Advanced → ESP Flash*)
always flashes the `m5stack_atom` environment by name (`SENSOR_FIRMWARE_ENV` in
`apps/server/vibesensor/updates/firmware/esp_flash_types.py`) and passes its
`chip` to esptool, so other envs in the bundle (such as the ESP32-C3 build) are
never picked by position. Release validation fails when `m5stack_atom` is missing.

## Tuning

Sample rate, frame size, queue lengths, Wi-Fi timing, the poll interval and the
pin mapping are plain constants in `src/runtime_config.h`. `static_assert`s next
to them reject combinations that cannot work (a rate the ADXL345 does not have, a
frame that does not fit one datagram, a poll interval too long for the FIFO).
Keep the poll jitter, see "Sampling cadence note". The UDP ports come from the
server's defaults through `include/vibesensor_contracts.h`.

## Sample timing

The sampling task polls the ADXL345 FIFO (stream mode, 32 entries plus the
output registers) and drains everything in it on each poll. It does not pace
the samples: the ADXL345 does, with its own oscillator, which is not trimmed.
One ATOM Lite unit measured ~823 Hz for a nominal 800 Hz (+2.9 %), wandering
by a few tenths of a percent over seconds.

- `SampleClock` (`lib/sample_timing`) stamps each drained sample on the ESP
  clock. Each poll's FIFO depth places the oldest entry in time; a
  second-order loop tracks the sensor's real period and phase from those
  estimates (Q16 fixed-point microseconds).
- `Resampler` interpolates the stamped stream (32-tap Kaiser-windowed sinc,
  64 phases) onto an exact grid of the declared rate on the ESP clock. Frames
  therefore carry exactly 800 samples per second and each `t0_us` is the real
  time of the frame's first sample, as the protocol says; the server needs no
  knowledge of the sensor's oscillator.

Measured on hardware: 799.6 samples/s at the Pi (2.5 min), and `t0_us` stays
40-70 ms behind the recording start over 10 minutes. Do not pace samples with a
timer instead: earlier firmware re-armed a one-shot timer per sample, and callback
latency put `t0_us` ~55 ms per second behind real time.

## Sampling cadence note

The I2C read cadence must not be periodic: the bus and supply activity of each
read couples into the measurement, so a fixed cadence imprints a line plus
harmonics on the spectrum (#507, #508; it came back at 47.03 Hz once when a
later change made the refills deterministic again).

The poll interval is therefore drawn uniformly from
`kSamplingPollIntervalUs` +/- `kSamplingPollJitterUs`
(10 +/- 5 ms, xorshift32), so burst sizes vary between ~4 and ~13 samples with
bounded work per poll. A/B at rest on hardware (45 s raw captures, Hann FFT,
LSB):

| Poll cadence | Line | x / y / z |
|---|---|---|
| fixed 10 ms (no jitter) | 97.65 Hz (poll rate) | 1.13 / 1.26 / 1.36, plus 195.3 Hz and +/-9.8 Hz sidebands |
| dithered 10 +/- 5 ms | none above the ~0.1 LSB floor | 0.11 / 0.13 / 0.15 at 97.65 Hz |

Do not make the poll or burst cadence periodic again.

The sampling task is pinned to the core the Arduino loop task does not use (core
0 on the ATOM Lite, whose loop task runs on core 1; the single core of an
ESP32-C3).

Default ATOM Lite Unit-port mapping used in this repo (4-pin Unit cable):

- `SDA = GPIO26`
- `SCL = GPIO32`
- `ADDR = 0x53`
