# Authoritative Protocol & Ports Contract

This document is generated from code.

- Regenerate with: `make sync-contracts`
- Check without writing: `python tools/config/generate_contract_reference_doc.py --check`
- Source of truth:
  - `apps/server/vibesensor/ingest/protocol_wire.py` (message ids and the
    field layouts the tables below are rendered from)
  - `apps/server/vibesensor/app/config_defaults.py`
  - `tools/config/generate_contract_reference_doc.py`
- The firmware codec (`firmware/esp/lib/vibesensor_proto/`) is checked against
  packets from the server codec by
  `python tools/firmware/generate_protocol_contract_fixtures.py --check` and
  `pio test -e native`. The same generator writes the three UDP ports to
  `firmware/esp/include/vibesensor_contracts.h`.

## Network contract

- HTTP API/UI server port: `80`
- UDP data ingest port: `9000`. Sensors send DATA to it; the server
  answers each frame with DATA_ACK to the address the frame came from.
- UDP control/identify port: `9001`. Sensors send HELLO and ACK to it.
- Sensor control port: `9010` plus the last `sensor_id`
  byte modulo 100, announced in HELLO. The server sends HELLO_ACK and CMD to it.

## Wire protocol version, message types and commands

- Version: `1`
- All multi-byte fields are little-endian. Packets have no padding.

| Message | Id | Direction |
|---|---|---|
| HELLO | `1` | sensor to server |
| DATA | `2` | sensor to server |
| CMD | `3` | server to sensor |
| ACK | `4` | sensor to server |
| DATA_ACK | `5` | server to sensor |
| HELLO_ACK | `6` | server to sensor |

| Command (`cmd_id` in CMD) | Id |
|---|---|
| CMD_IDENTIFY (blink the LED) | `1` |
| CMD_SYNC_CLOCK (clock exchange, see `docs/time_alignment.md`) | `2` |

- HELLO `capabilities` bit `0x01`: the sensor waits for
  HELLO_ACK before it sends DATA.

## Packet layouts

Types: `u8`/`u16`/`u32`/`u64` unsigned, `i64` signed, `bytes[n]` raw bytes. An
offset such as `21 + name_len` follows a variable-length field.

### HELLO (21 bytes plus the two strings)

| Offset | Bytes | Type | Field | Meaning |
|---|---|---|---|---|
| 0 | 1 | u8 | `msg_type` | Message type id (table above). |
| 1 | 1 | u8 | `version` | Wire protocol version. |
| 2 | 6 | bytes[6] | `sensor_id` | The sensor's id: its 6-byte MAC address. |
| 8 | 2 | u16 | `control_port` | UDP port the sensor listens on for CMD and HELLO_ACK. |
| 10 | 2 | u16 | `sample_rate_hz` | Sample rate of the DATA frames. |
| 12 | 2 | u16 | `frame_samples` | Samples in a full DATA frame. |
| 14 | 1 | u8 | `name_len` | Length of `name` in bytes. |
| 15 | `name_len` | bytes | `name` | Sensor name, UTF-8, at most 32 bytes. |
| 15 + `name_len` | 1 | u8 | `firmware_version_len` | Length of `firmware_version` in bytes. |
| 16 + `name_len` | `firmware_version_len` | bytes | `firmware_version` | Firmware build identity, UTF-8, at most 32 bytes. |
| 16 + `name_len` + `firmware_version_len` | 4 | u32 | `queue_overflow_drops` | Frames the sensor dropped because its send queue was full. |
| 20 + `name_len` + `firmware_version_len` | 1 | u8 | `capabilities` | Capability bit flags (above). |

### DATA (22-byte header plus samples)

| Offset | Bytes | Type | Field | Meaning |
|---|---|---|---|---|
| 0 | 1 | u8 | `msg_type` | Message type id (table above). |
| 1 | 1 | u8 | `version` | Wire protocol version. |
| 2 | 6 | bytes[6] | `sensor_id` | The sensor's id: its 6-byte MAC address. |
| 8 | 4 | u32 | `seq` | Frame sequence number; a gap means lost frames. |
| 12 | 8 | u64 | `t0_us` | Time of the frame's first sample in microseconds: the sensor clock plus the offset of the last CMD_SYNC_CLOCK. |
| 20 | 2 | u16 | `sample_count` | Number of samples that follow. |

The header is followed by `sample_count` samples of 6 bytes
each: `x`, `y`, `z` as `i16`, in raw ADXL345 counts.

### CMD identify (15 bytes)

Every CMD starts with the same 13-byte header, up to and
including `cmd_seq`.

| Offset | Bytes | Type | Field | Meaning |
|---|---|---|---|---|
| 0 | 1 | u8 | `msg_type` | Message type id (table above). |
| 1 | 1 | u8 | `version` | Wire protocol version. |
| 2 | 6 | bytes[6] | `sensor_id` | The sensor's id: its 6-byte MAC address. |
| 8 | 1 | u8 | `cmd_id` | Command id (table above). |
| 9 | 4 | u32 | `cmd_seq` | Command sequence number; the ACK repeats it. |
| 13 | 2 | u16 | `duration_ms` | How long to blink the LED. |

### CMD sync clock (33 bytes)

| Offset | Bytes | Type | Field | Meaning |
|---|---|---|---|---|
| 0 | 1 | u8 | `msg_type` | Message type id (table above). |
| 1 | 1 | u8 | `version` | Wire protocol version. |
| 2 | 6 | bytes[6] | `sensor_id` | The sensor's id: its 6-byte MAC address. |
| 8 | 1 | u8 | `cmd_id` | Command id (table above). |
| 9 | 4 | u32 | `cmd_seq` | Command sequence number; the ACK repeats it. |
| 13 | 8 | u64 | `server_time_us` | Server monotonic time when the command was sent. |
| 21 | 8 | i64 | `applied_offset_us` | Offset the sensor adds to its clock for `t0_us`; applied only when `round_trip_us` is not zero. |
| 29 | 4 | u32 | `round_trip_us` | Round trip the server measured for the exchange the offset comes from; zero for an exchange that only measures. |

### ACK (13 bytes)

| Offset | Bytes | Type | Field | Meaning |
|---|---|---|---|---|
| 0 | 1 | u8 | `msg_type` | Message type id (table above). |
| 1 | 1 | u8 | `version` | Wire protocol version. |
| 2 | 6 | bytes[6] | `sensor_id` | The sensor's id: its 6-byte MAC address. |
| 8 | 4 | u32 | `cmd_seq` | Command sequence number; the ACK repeats it. |
| 12 | 1 | u8 | `status` | `0` done, `2` unknown command. |

### ACK of a sync clock command (29 bytes)

| Offset | Bytes | Type | Field | Meaning |
|---|---|---|---|---|
| 0 | 1 | u8 | `msg_type` | Message type id (table above). |
| 1 | 1 | u8 | `version` | Wire protocol version. |
| 2 | 6 | bytes[6] | `sensor_id` | The sensor's id: its 6-byte MAC address. |
| 8 | 4 | u32 | `cmd_seq` | Command sequence number; the ACK repeats it. |
| 12 | 1 | u8 | `status` | `0` done, `2` unknown command. |
| 13 | 8 | u64 | `device_receive_us` | Sensor clock when the command arrived. |
| 21 | 8 | u64 | `device_send_us` | Sensor clock when this ACK was sent. |

### DATA_ACK (12 bytes)

| Offset | Bytes | Type | Field | Meaning |
|---|---|---|---|---|
| 0 | 1 | u8 | `msg_type` | Message type id (table above). |
| 1 | 1 | u8 | `version` | Wire protocol version. |
| 2 | 6 | bytes[6] | `sensor_id` | The sensor's id: its 6-byte MAC address. |
| 8 | 4 | u32 | `last_seq_received` | `seq` of the DATA frame being acknowledged. |

### HELLO_ACK (8 bytes)

| Offset | Bytes | Type | Field | Meaning |
|---|---|---|---|---|
| 0 | 1 | u8 | `msg_type` | Message type id (table above). |
| 1 | 1 | u8 | `version` | Wire protocol version. |
| 2 | 6 | bytes[6] | `sensor_id` | The sensor's id: its 6-byte MAC address. |

## Hello handshake

- Firmware sends the canonical HELLO packet shape, including the capabilities byte.
- Server replies to HELLO packets with `HELLO_ACK` on the sensor control port.
- Firmware waits for `HELLO_ACK` before sending DATA frames, so the control path
  is validated before streaming starts.
- Firmware binds its control port at `9010` (`VS_FIRMWARE_CONTROL_PORT_BASE`) plus
  the last sensor-id (MAC) byte modulo 100, and announces it in HELLO. A sensor
  keeps streaming across a server restart and says HELLO only every 2 s, so the
  server predicts that port for DATA that arrives before the first HELLO (to
  start clock sync at once); the announced port replaces the prediction.
- HELLO `firmware_version` (at most 32 bytes) is the firmware build identity
  `fw-<YYYYMMDD.HHMM>+<12-hex digest>`, stamped at build time by
  `tools/firmware/firmware_build_version.py`: a digest of the firmware build
  inputs plus the date of the newest commit touching them. It does not change
  with the server release. Older firmware sends a server-release stamp
  (`2026.10.4.36+<commit>`), `0.0.0-dev+<commit>` or `esp32-atom-0.1`.
- The server compares it with the `firmware_version` of the bundled build it
  flashes (`flash.json`) and reports `firmware_status` (`current` / `outdated` /
  `unknown`) per sensor in `/api/sensors`, the live feed and `/api/health`.
