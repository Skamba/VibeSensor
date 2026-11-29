# Workstream B: firmware, Pi image, root side, wire contract

Branch `worktree-agent-a5962dd2e5e095578`, based on `c0133a6`. Findings are
from the [2026-11-29 audit](../README.md). Every finding in this workstream's
scope is fixed; none was skipped.

## Findings

| ID | Result | What changed | Files |
|---|---|---|---|
| SRE-3 (hardware half) | Fixed | systemd pings the SoC watchdog: a drop-in with `RuntimeWatchdogSec=15s` (the longest the BCM2835 watchdog supports) is installed as `/etc/systemd/system.conf.d/90-vibesensor-watchdog.conf`, and the image's `config.txt` sets `dtparam=watchdog=on`. `assert_hardware_watchdog` in image validation checks both. The service watchdog (`WatchdogSec` in `vibesensor.service`) is workstream A's. | `apps/server/systemd/vibesensor-watchdog.conf`, `apps/server/scripts/install_systemd_units.sh`, `infra/pi-image/pi-gen/templates/stage-vibesensor/01-headless-boot/00-run.sh`, `infra/pi-image/pi-gen/lib/image_validation.sh`, `infra/pi-image/pi-gen/README.md`, `.github/instructions/pi-image.instructions.md`, tests in `tests/hygiene/test_pi_image_static_guardrails.py` and `test_root_side.py` |
| SRE-7 | Fixed | The sampling task enrols in the task watchdog and feeds it only on polls its timer starts, so a hung I2C transaction or a dead poll timer resets the sensor (`task_wdt`). The task waits at most 250 ms for the timer, then polls and re-arms it, so one failed `esp_timer_start_once` no longer parks it. A failed `begin_sampling` restarts the sensor after 2 s. The watchdog timeout moved to `kTaskWatchdogTimeoutMs`, with `static_assert`s tying the wait to the poll interval and the watchdog. The reviewer's other suggestion (reboot when the snapshot shows no new reads) was not added: the watchdog covers the same two cases without a second recovery path. | `firmware/esp/src/runtime_sampling.{h,cpp}`, `src/main.cpp`, `src/runtime_config.h`, `HARDENING.md`, `README.md`, `test/test_runtime_sampling/test_main.cpp`, `test/native_support/{esp_task_wdt.h,esp_timer.h,esp_err.h,freertos/*}` |
| SRE-9 | Fixed | The stage step fails when it cannot embed the baseline firmware bundle, and image validation fails when the image has none. `ALLOW_MISSING_BASELINE_FIRMWARE=1` accepts such an image for offline builds, with a warning. | `infra/pi-image/pi-gen/templates/stage-vibesensor/00-vibesensor/00-run.sh.template`, `lib/common.sh`, `lib/stage_assembly.sh`, `lib/image_validation.sh`, `pi-gen/README.md`, `tests/hygiene/test_pi_image_static_guardrails.py` |
| SRE-10 | Fixed | `hotspot_nmcli.sh` installs its `ERR` trap first, logs to stdout (the journal) and only best-effort to `/var/log/wifi/hotspot.log`, so a full or read-only `/var/log` no longer kills it before it can say why. The NetworkManager drop-ins are rewritten, and NetworkManager reloaded, only when they differ. The AP profile is kept when every field the script sets (the stored PSK included, never put on a command line) already matches; it is recreated otherwise or when it does not come up. Diagnostic dumps run only on recreate or failure. The unit backs off from 5 s to one retry every 2 min (`RestartSteps`/`RestartMaxDelaySec`, systemd 254+; the image is trixie). | `apps/server/root-helpers/hotspot_nmcli.sh`, `apps/server/systemd/vibesensor-hotspot.service`, `apps/server/README.md`, `docs/operational-runbooks.md`, `tests/root_helpers/test_hotspot_nmcli.py` |
| SRE-11 | Fixed | The staged helper directory is flushed (`sync`) and exchanged with the installed one by `renameat2(RENAME_EXCHANGE)` (system `python3 -I`, since `mv --exchange` needs coreutils 9.5), so `/usr/local/lib/vibesensor` exists, complete, at every instant. A first install, with nothing to exchange, still uses `mv`. The reviewer's symlink flip was not used: the exchange gives the same guarantee without changing the path every unit and the privileged helper use. | `apps/server/scripts/install_systemd_units.sh`, `tests/hygiene/test_root_side.py` |
| ARC-12 | Fixed | The three unused `VS_FIELD_*` macros are gone. `firmware/esp/include/vibesensor_contracts.h` is now written by `generate_protocol_contract_fixtures.py` from the server's port defaults (`config_defaults.py`, `FIRMWARE_CONTROL_PORT_BASE`), and its `--check` fails on drift. The docs generator reads the ports from the same constants instead of a literal `9010`. | `firmware/esp/include/vibesensor_contracts.h`, `tools/firmware/generate_protocol_contract_fixtures.py`, `tools/config/generate_contract_reference_doc.py`, `apps/server/vibesensor/ingest/registry.py`, `tests/hygiene/test_generated_wire_contracts.py` |
| MIN-8 | Fixed | `kFrameSamples` is computed by `clamp_frame_samples()` (now `constexpr`, with `max_frame_samples()`), the helper the native tests cover. `pack_data_ack`, `pack_hello_ack` and `kCmdIdentifyBytes` are deleted from the firmware (the transport test builds its HELLO_ACK bytes inline; the server-side packers, the Python fixtures and the firmware's ACK parser tests still pin both layouts). The unread `VIBESENSOR_ATOM_ESP32_PICO` build flag is gone. | `firmware/esp/lib/reliability/reliability.h`, `lib/vibesensor_proto/vibesensor_proto.{h,cpp}`, `src/runtime_config.h`, `platformio.ini`, `test/test_protocol_contract/test_main.cpp`, `test/test_runtime_transport/test_main.cpp` |
| NEW-3 | Fixed | `protocol_wire.py` declares each packet's fields once, in wire order (name, struct code); its `struct.Struct`s are built from that declaration and `docs/protocol.md` gets a generated table per packet (offset, size, type, field, meaning). The doc now lists `CMD_SYNC_CLOCK`, has a `--check` mode, and its hand-typed field lists are gone. The README protocol table gains HELLO_ACK, the full HELLO contents and the clock-sync command. | `apps/server/vibesensor/ingest/protocol_wire.py`, `tools/config/generate_contract_reference_doc.py`, `docs/protocol.md`, `README.md`, `firmware/esp/README.md`, `tests/ingest/test_protocol_wire_layout.py`, `tests/hygiene/test_generated_wire_contracts.py` |
| TST-4 | Fixed | `test/test_adxl345` compiles the real `lib/adxl345/adxl345.cpp` against a fake `TwoWire` (`test/native_support/Wire.h`) that scripts register reads and records writes. Eleven cases cover the rate codes, the init write order, identity and bus failures, the FIFO entry count, little-endian signed XYZ decoding, partial drains and bus recovery. | `firmware/esp/test/test_adxl345/test_main.cpp`, `test/native_support/{Wire.h,Arduino.h}`, `platformio.ini`, `firmware/esp/README.md` |

## Validation

All run in the worktree on the final tree, with Python 3.13.5 and PlatformIO
Core 6.2.0 (toolchains were already cached, so nothing had to be downloaded).

| Command | Result |
|---|---|
| `make lint` (Ruff, ShellCheck, deptry, import-linter, config preflight) | passed |
| `make typecheck-backend` | passed, no issues in 410 files |
| `pytest apps/server/tests/hygiene apps/server/tests/root_helpers apps/server/tests/ingest` | 413 passed |
| `python tools/firmware/generate_protocol_contract_fixtures.py --check` | passed |
| `python tools/config/generate_contract_reference_doc.py --check` | passed |
| `make sync-contracts` | no diff |
| `cd firmware/esp && pio test -e native` | 12 suites, 82 test cases passed |
| `cd firmware/esp && pio run` (after `pio run -t clean`; `m5stack_atom`) | passed |
| `cd firmware/esp && pio run -e esp32-c3-devkitm-1` | passed |
| `make test` | 4,110 passed in 15 min 16 s (the machine was shared with other fixers) |

`ROOT_SIDE_DIGEST` in `apps/server/vibesensor/common/root_side.py` matches the
tree (`test_release_digest_matches_the_root_side_tree` passes).

## Not run

- The Pi image build (`BUILD_MODE=image ./infra/pi-image/pi-gen/build.sh`) and
  `validate-image.sh` against a real image: they need Docker, qemu and a
  multi-gigabyte download. The validation functions this workstream added
  (`assert_hardware_watchdog`, `assert_baseline_firmware`) are exercised by the
  static guardrail tests against fixture trees.
- Hardware: nothing was flashed to a sensor, and no Pi was booted, so the
  watchdog resets (Pi and sensor), the hotspot on a read-only `/var/log` and the
  `renameat2` exchange on the Pi's kernel are tested only through fakes and
  sandboxes.

## Merge notes

- `ROOT_SIDE_DIGEST` covers every file in `apps/server/root-helpers/`,
  `scripts/` and `systemd/`. Workstream A also changes `systemd/vibesensor.service`,
  so the two branches will conflict on that one line. After merging both,
  recompute it from the merged tree (the failure message of
  `tests/hygiene/test_root_side.py` prints the value) rather than picking
  either side.
- The commits before this record carry a `Co-Authored-By: Claude Fable 5.2`
  trailer from the agent that wrote them; they were not rewritten.
