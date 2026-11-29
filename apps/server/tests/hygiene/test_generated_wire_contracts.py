"""The committed wire-contract artifacts must match what the backend generates.

``docs/protocol.md`` and the firmware's ``vibesensor_contracts.h`` (UDP ports)
are generated from the server's wire layouts and defaults; a hand edit or a
changed constant without a regeneration fails here.
"""

from __future__ import annotations

import importlib.util
import sys
from types import ModuleType

import pytest

from tests._paths import REPO_ROOT
from vibesensor.app.config_defaults import DEFAULT_CONFIG
from vibesensor.ingest import protocol_wire
from vibesensor.ingest.registry import FIRMWARE_CONTROL_PORT_BASE


def _load(relative_path: str) -> ModuleType:
    path = REPO_ROOT / relative_path
    spec = importlib.util.spec_from_file_location(f"{path.stem}_for_tests", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


contract_doc = _load("tools/config/generate_contract_reference_doc.py")
firmware_contracts = _load("tools/firmware/generate_protocol_contract_fixtures.py")


def test_protocol_doc_is_up_to_date() -> None:
    committed = (REPO_ROOT / "docs" / "protocol.md").read_text(encoding="utf-8")
    assert committed == contract_doc.render_contract_reference_markdown(), (
        "docs/protocol.md is out of date; run make sync-contracts"
    )


def test_protocol_doc_lists_every_field_of_every_packet() -> None:
    rendered = contract_doc.render_contract_reference_markdown()
    layouts = [
        value
        for name, value in vars(protocol_wire).items()
        if name.endswith("_FIELDS") and not name.startswith("_")
    ]
    assert len(layouts) == 10
    for layout in layouts:
        for field_name, _code in layout:
            assert f"| `{field_name}` |" in rendered
    # Offsets come from the layout: DATA's t0_us follows a 4-byte seq at 8.
    assert "| 12 | 8 | u64 | `t0_us` |" in rendered
    assert "| 16 + `name_len` + `firmware_version_len` | 4 | u32 | `queue_overflow_drops` |" in (
        rendered
    )
    assert f"| `{protocol_wire.CMD_SYNC_CLOCK}` |\n\n- HELLO `capabilities`" in rendered
    assert "| CMD_SYNC_CLOCK (clock exchange" in rendered


def test_protocol_doc_check_mode_reports_drift(
    monkeypatch: pytest.MonkeyPatch, tmp_path, capsys: pytest.CaptureFixture[str]
) -> None:
    stale = tmp_path / "protocol.md"
    stale.write_text("# stale\n", encoding="utf-8")
    monkeypatch.setattr(contract_doc, "PROTOCOL_DOC_PATH", stale)
    monkeypatch.setattr(sys, "argv", ["generate_contract_reference_doc.py", "--check"])

    assert contract_doc.main() == 1
    assert "out of date" in capsys.readouterr().err
    assert stale.read_text(encoding="utf-8") == "# stale\n"


def test_firmware_contract_headers_are_up_to_date(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["generate_protocol_contract_fixtures.py", "--check"])
    assert firmware_contracts.main() == 0


def test_firmware_ports_come_from_the_server_defaults() -> None:
    header = firmware_contracts.render_contracts_header()
    udp = DEFAULT_CONFIG["udp"]
    assert isinstance(udp, dict)
    assert f"#define VS_SERVER_UDP_DATA_PORT {udp['data_port']}\n" in header
    assert f"#define VS_SERVER_UDP_CONTROL_PORT {udp['control_port']}\n" in header
    assert f"#define VS_FIRMWARE_CONTROL_PORT_BASE {FIRMWARE_CONTROL_PORT_BASE}\n" in header


def test_firmware_contract_check_reports_a_stale_ports_header(
    monkeypatch: pytest.MonkeyPatch, tmp_path, capsys: pytest.CaptureFixture[str]
) -> None:
    stale = tmp_path / "vibesensor_contracts.h"
    stale.write_text("#define VS_SERVER_UDP_DATA_PORT 1\n", encoding="utf-8")
    monkeypatch.setattr(firmware_contracts, "CONTRACTS_OUTPUT", stale)
    monkeypatch.setattr(firmware_contracts, "ROOT", tmp_path)
    monkeypatch.setattr(firmware_contracts, "OUTPUT", tmp_path / "fixtures.h")
    (tmp_path / "fixtures.h").write_text(firmware_contracts.render_header(), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["generate_protocol_contract_fixtures.py", "--check"])

    assert firmware_contracts.main() == 1
    assert "vibesensor_contracts.h is out of date" in capsys.readouterr().err
