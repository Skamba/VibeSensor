from __future__ import annotations

from vibesensor.speed.gps_transport import GPSTransportState


def test_ingest_message_applies_a_tpv_report_to_the_transport_state() -> None:
    transport = GPSTransportState(gps_enabled=True)

    assert transport.ingest_message(
        {
            "class": "TPV",
            "mode": 3,
            "speed": 12.5,
            "epx": 1.2,
            "epy": 2.3,
            "epv": 3.4,
            "device": "/dev/ttyUSB0",
        }
    )

    assert transport.speed_mps == 12.5
    assert transport.device_info == "/dev/ttyUSB0"
    assert transport.last_fix_mode == 3
    assert (transport.last_epx_m, transport.last_epy_m, transport.last_epv_m) == (1.2, 2.3, 3.4)
    assert transport.last_update_ts is not None


def test_ingest_message_leaves_the_speed_alone_for_a_non_tpv_message() -> None:
    transport = GPSTransportState(gps_enabled=True)

    assert transport.ingest_message({"class": "SKY", "satellites": []}) is False

    assert transport.speed_mps is None
    assert transport.last_fix_mode is None
