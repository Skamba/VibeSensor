from __future__ import annotations

from vibesensor.speed.gps_transport import GPSTransportState
from vibesensor.speed.gpsd_message_handler import NormalizedTpvData


def test_ingest_message_delegates_normalized_tpv_to_apply_tpv(
    monkeypatch,
) -> None:
    transport = GPSTransportState(gps_enabled=True)
    captured: list[NormalizedTpvData] = []

    def _capture(tpv: NormalizedTpvData) -> None:
        captured.append(tpv)

    monkeypatch.setattr(transport, "_apply_tpv", _capture)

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

    assert captured == [
        NormalizedTpvData(
            mode=3,
            speed=12.5,
            epx=1.2,
            epy=2.3,
            epv=3.4,
            device="/dev/ttyUSB0",
        )
    ]
