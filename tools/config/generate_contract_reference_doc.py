"""Render the checked-in contract reference markdown (docs/protocol.md) from backend sources.

Written by ``tools/config/sync_contracts.py`` (``make sync-contracts``). Run this
file with ``--check`` to verify the committed document without writing it.
"""

from __future__ import annotations

import argparse
import struct
import sys
from pathlib import Path

from vibesensor.app.config_defaults import DEFAULT_CONFIG
from vibesensor.common.json_types import JsonObject
from vibesensor.ingest.protocol_validator import HELLO_MAX_NAME_BYTES
from vibesensor.ingest.protocol_wire import (
    ACK_FIELDS,
    ACK_SYNC_CLOCK_FIELDS,
    BYTES_PER_SAMPLE,
    CMD_HEADER_BYTES,
    CMD_IDENTIFY,
    CMD_IDENTIFY_FIELDS,
    CMD_SYNC_CLOCK,
    CMD_SYNC_CLOCK_FIELDS,
    DATA_ACK_FIELDS,
    DATA_HEADER_FIELDS,
    HELLO_ACK_FIELDS,
    HELLO_BASE_FIELDS,
    HELLO_CAP_EXPLICIT_ACK,
    HELLO_FIXED_BYTES,
    HELLO_TAIL_FIELDS,
    MSG_ACK,
    MSG_CMD,
    MSG_DATA,
    MSG_DATA_ACK,
    MSG_HELLO,
    MSG_HELLO_ACK,
    VERSION,
    WireField,
    is_variable_length,
)
from vibesensor.ingest.registry import FIRMWARE_CONTROL_PORT_BASE

ROOT = Path(__file__).resolve().parents[2]
PROTOCOL_DOC_PATH = ROOT / "docs" / "protocol.md"
SCRIPT_PATH = "tools/config/generate_contract_reference_doc.py"

_TYPE_NAMES = {
    "B": "u8",
    "H": "u16",
    "I": "u32",
    "Q": "u64",
    "q": "i64",
    "6s": "bytes[6]",
}

# What a field means, by name. A layout field without a note fails the render,
# so a new wire field cannot reach the document unexplained.
_FIELD_NOTES = {
    "msg_type": "Message type id (table above).",
    "version": "Wire protocol version.",
    "sensor_id": "The sensor's id: its 6-byte MAC address.",
    "control_port": "UDP port the sensor listens on for CMD and HELLO_ACK.",
    "sample_rate_hz": "Sample rate of the DATA frames.",
    "frame_samples": "Samples in a full DATA frame.",
    "name_len": "Length of `name` in bytes.",
    "name": f"Sensor name, UTF-8, at most {HELLO_MAX_NAME_BYTES} bytes.",
    "firmware_version_len": "Length of `firmware_version` in bytes.",
    "firmware_version": (
        f"Firmware build identity, UTF-8, at most {HELLO_MAX_NAME_BYTES} bytes."
    ),
    "queue_overflow_drops": "Frames the sensor dropped because its send queue was full.",
    "capabilities": "Capability bit flags (above).",
    "seq": "Frame sequence number; a gap means lost frames.",
    "t0_us": (
        "Time of the frame's first sample in microseconds: the sensor clock plus "
        "the offset of the last CMD_SYNC_CLOCK."
    ),
    "sample_count": "Number of samples that follow.",
    "cmd_id": "Command id (table above).",
    "cmd_seq": "Command sequence number; the ACK repeats it.",
    "duration_ms": "How long to blink the LED.",
    "server_time_us": "Server monotonic time when the command was sent.",
    "applied_offset_us": (
        "Offset the sensor adds to its clock for `t0_us`; applied only when "
        "`round_trip_us` is not zero."
    ),
    "round_trip_us": (
        "Round trip the server measured for the exchange the offset comes from; "
        "zero for an exchange that only measures."
    ),
    "status": "`0` done, `2` unknown command.",
    "device_receive_us": "Sensor clock when the command arrived.",
    "device_send_us": "Sensor clock when this ACK was sent.",
    "last_seq_received": "`seq` of the DATA frame being acknowledged.",
}


def _field_table(fields: tuple[WireField, ...]) -> str:
    """Render one packet layout as a Markdown table of offset, size, type and name."""
    rows = ["| Offset | Bytes | Type | Field | Meaning |", "|---|---|---|---|---|"]
    offset = 0
    after: list[str] = []  # variable-length fields the offset already follows
    for name, code in fields:
        shown_offset = " + ".join([str(offset), *(f"`{length}`" for length in after)])
        if is_variable_length(code):
            length_field = code.removeprefix("s:")
            rows.append(
                f"| {shown_offset} | `{length_field}` | bytes | `{name}` | {_FIELD_NOTES[name]} |"
            )
            after.append(length_field)
            continue
        size = struct.calcsize("<" + code)
        rows.append(
            f"| {shown_offset} | {size} | {_TYPE_NAMES[code]} | `{name}` | {_FIELD_NOTES[name]} |"
        )
        offset += size
    return "\n".join(rows)


def _fixed_size(fields: tuple[WireField, ...]) -> int:
    return struct.calcsize("<" + "".join(code for _name, code in fields))


def render_contract_reference_markdown() -> str:
    """Render the public API contract reference as a Markdown string."""
    udp_raw = DEFAULT_CONFIG["udp"]
    srv_raw = DEFAULT_CONFIG["server"]
    assert isinstance(udp_raw, dict), "DEFAULT_CONFIG['udp'] must be a dict"
    assert isinstance(srv_raw, dict), "DEFAULT_CONFIG['server'] must be a dict"
    udp: JsonObject = udp_raw
    srv: JsonObject = srv_raw
    data_port = int(str(udp["data_port"]))
    control_port = int(str(udp["control_port"]))
    server_http_port = int(str(srv["port"]))

    return f"""# Authoritative Protocol & Ports Contract

This document is generated from code.

- Regenerate with: `make sync-contracts`
- Check without writing: `python {SCRIPT_PATH} --check`
- Source of truth:
  - `apps/server/vibesensor/ingest/protocol_wire.py` (message ids and the
    field layouts the tables below are rendered from)
  - `apps/server/vibesensor/app/config_defaults.py`
  - `{SCRIPT_PATH}`
- The firmware codec (`firmware/esp/lib/vibesensor_proto/`) is checked against
  packets from the server codec by
  `python tools/firmware/generate_protocol_contract_fixtures.py --check` and
  `pio test -e native`. The same generator writes the three UDP ports to
  `firmware/esp/include/vibesensor_contracts.h`.

## Network contract

- HTTP API/UI server port: `{server_http_port}`
- UDP data ingest port: `{data_port}`. Sensors send DATA to it; the server
  answers each frame with DATA_ACK to the address the frame came from.
- UDP control/identify port: `{control_port}`. Sensors send HELLO and ACK to it.
- Sensor control port: `{FIRMWARE_CONTROL_PORT_BASE}` plus the last `sensor_id`
  byte modulo 100, announced in HELLO. The server sends HELLO_ACK and CMD to it.

## Wire protocol version, message types and commands

- Version: `{VERSION}`
- All multi-byte fields are little-endian. Packets have no padding.

| Message | Id | Direction |
|---|---|---|
| HELLO | `{MSG_HELLO}` | sensor to server |
| DATA | `{MSG_DATA}` | sensor to server |
| CMD | `{MSG_CMD}` | server to sensor |
| ACK | `{MSG_ACK}` | sensor to server |
| DATA_ACK | `{MSG_DATA_ACK}` | server to sensor |
| HELLO_ACK | `{MSG_HELLO_ACK}` | server to sensor |

| Command (`cmd_id` in CMD) | Id |
|---|---|
| CMD_IDENTIFY (blink the LED) | `{CMD_IDENTIFY}` |
| CMD_SYNC_CLOCK (clock exchange, see `docs/time_alignment.md`) | `{CMD_SYNC_CLOCK}` |

- HELLO `capabilities` bit `0x{HELLO_CAP_EXPLICIT_ACK:02x}`: the sensor waits for
  HELLO_ACK before it sends DATA.

## Packet layouts

Types: `u8`/`u16`/`u32`/`u64` unsigned, `i64` signed, `bytes[n]` raw bytes. An
offset such as `21 + name_len` follows a variable-length field.

### HELLO ({HELLO_FIXED_BYTES} bytes plus the two strings)

{_field_table((*HELLO_BASE_FIELDS, *HELLO_TAIL_FIELDS))}

### DATA ({_fixed_size(DATA_HEADER_FIELDS)}-byte header plus samples)

{_field_table(DATA_HEADER_FIELDS)}

The header is followed by `sample_count` samples of {BYTES_PER_SAMPLE} bytes
each: `x`, `y`, `z` as `i16`, in raw ADXL345 counts.

### CMD identify ({_fixed_size(CMD_IDENTIFY_FIELDS)} bytes)

Every CMD starts with the same {CMD_HEADER_BYTES}-byte header, up to and
including `cmd_seq`.

{_field_table(CMD_IDENTIFY_FIELDS)}

### CMD sync clock ({_fixed_size(CMD_SYNC_CLOCK_FIELDS)} bytes)

{_field_table(CMD_SYNC_CLOCK_FIELDS)}

### ACK ({_fixed_size(ACK_FIELDS)} bytes)

{_field_table(ACK_FIELDS)}

### ACK of a sync clock command ({_fixed_size(ACK_SYNC_CLOCK_FIELDS)} bytes)

{_field_table(ACK_SYNC_CLOCK_FIELDS)}

### DATA_ACK ({_fixed_size(DATA_ACK_FIELDS)} bytes)

{_field_table(DATA_ACK_FIELDS)}

### HELLO_ACK ({_fixed_size(HELLO_ACK_FIELDS)} bytes)

{_field_table(HELLO_ACK_FIELDS)}

## Hello handshake

- Firmware sends the canonical HELLO packet shape, including the capabilities byte.
- Server replies to HELLO packets with `HELLO_ACK` on the sensor control port.
- Firmware waits for `HELLO_ACK` before sending DATA frames, so the control path
  is validated before streaming starts.
- Firmware binds its control port at `{FIRMWARE_CONTROL_PORT_BASE}` (`VS_FIRMWARE_CONTROL_PORT_BASE`) plus
  the last sensor-id (MAC) byte modulo 100, and announces it in HELLO. A sensor
  keeps streaming across a server restart and says HELLO only every 2 s, so the
  server predicts that port for DATA that arrives before the first HELLO (to
  start clock sync at once); the announced port replaces the prediction.
- HELLO `firmware_version` (at most {HELLO_MAX_NAME_BYTES} bytes) is the firmware build identity
  `fw-<YYYYMMDD.HHMM>+<12-hex digest>`, stamped at build time by
  `tools/firmware/firmware_build_version.py`: a digest of the firmware build
  inputs plus the date of the newest commit touching them. It does not change
  with the server release. Older firmware sends a server-release stamp
  (`2026.10.4.36+<commit>`), `0.0.0-dev+<commit>` or `esp32-atom-0.1`.
- The server compares it with the `firmware_version` of the bundled build it
  flashes (`flash.json`) and reports `firmware_status` (`current` / `outdated` /
  `unknown`) per sensor in `/api/sensors`, the live feed and `/api/health`.
"""


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Render docs/protocol.md from backend sources."
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify the committed document is up to date instead of writing it.",
    )
    args = parser.parse_args()

    rendered = render_contract_reference_markdown()
    if args.check:
        if PROTOCOL_DOC_PATH.read_text(encoding="utf-8") != rendered:
            print(
                "docs/protocol.md is out of date. Run make sync-contracts.",
                file=sys.stderr,
            )
            return 1
        return 0
    PROTOCOL_DOC_PATH.write_text(rendered, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
