"""The stored settings snapshot: round trip, older rows and unreadable rows."""

from __future__ import annotations

import json
from pathlib import Path

from test_support.settings_services import write_raw_settings_snapshot

from vibesensor.domain.speed_source import SpeedSourceKind
from vibesensor.history.history_db import HistoryDB
from vibesensor.settings.sensor_config import SensorConfig
from vibesensor.settings.settings_store import SettingsSnapshot


def test_a_snapshot_reads_back_as_it_was_saved(tmp_path: Path) -> None:
    snapshot = SettingsSnapshot(
        cars=[
            {
                "id": "car-1",
                "name": "Staggered",
                "type": "coupe",
                "aspects": {
                    "front_tire_width_mm": 225.0,
                    "rear_tire_width_mm": 255.0,
                    "default_axle_for_speed": "front",
                },
                "variant": "sport",
                "order_reference_status": {
                    "selection_source_status": "exact_row",
                    "requires_manual_confirmation": True,
                    "tire_dimensions_confidence": "official_exact",
                    "transmission_name": "6MT",
                    "transmission_confidence": "family_default",
                },
            }
        ],
        activeCarId="car-1",
        speedSource=SpeedSourceKind.OBD2,
        speedSourceChosen=True,
        manualSpeedKph=60.0,
        staleTimeoutS=12.0,
        obdDeviceMac="02000000004d",
        obdDeviceName="OBDLink MX+",
        language="nl",
        speedUnit="mps",
        timeZone="Europe/Amsterdam",
        sensorsByMac={
            "112233445566": SensorConfig(name="Rear Left Wheel", location_code="rear_left_wheel")
        },
    )
    store = HistoryDB(tmp_path / "history.db").settings_store()

    store.save(snapshot)

    assert store.load() == snapshot


def test_a_snapshot_written_by_an_older_version_loads(tmp_path: Path) -> None:
    """Snapshots written before the car shape was shared (explicit null variant) still load."""

    raw = (
        '{"cars":[{"id":"car-1","name":"Daily","type":"wagon","aspects":'
        '{"tire_width_mm":225.0,"rim_in":17.0,"final_drive_ratio":3.5},"variant":null}],'
        '"activeCarId":"car-1","speedSource":"gps","manualSpeedKph":null,"staleTimeoutS":10.0,'
        '"obdDeviceMac":null,"obdDeviceName":null,"language":"en","speedUnit":"kmh",'
        '"sensorsByMac":{"112233445566":{"name":"Rear Left","location_code":"rear_left_wheel"}}}'
    )

    db = HistoryDB(tmp_path / "history.db")
    write_raw_settings_snapshot(db, raw)
    decoded = db.settings_store().load()

    assert decoded is not None
    assert decoded.cars == [
        {
            "id": "car-1",
            "name": "Daily",
            "type": "wagon",
            "aspects": {"tire_width_mm": 225.0, "rim_in": 17.0, "final_drive_ratio": 3.5},
            "variant": None,
        }
    ]
    assert decoded.activeCarId == "car-1"
    # No recorded choice: the speed-source config infers it (GPS was the default).
    assert decoded.speedSourceChosen is None
    assert decoded.sensorsByMac["112233445566"].location_code == "rear_left_wheel"


def test_a_snapshot_with_values_of_the_wrong_type_is_not_loaded(tmp_path: Path) -> None:
    raw = json.dumps(
        {
            "cars": [
                {
                    "id": "",
                    "name": "  Legacy Car  ",
                    "type": "  coupe  ",
                    "aspects": {"tire_width_mm": 245},
                    "variant": "",
                }
            ],
            "activeCarId": "missing-car",
            "speedSource": "manual",
            "manualSpeedKph": "80",
            "staleTimeoutS": "17",
            "obdDeviceMac": "02:00:00:00:00:4D",
            "obdDeviceName": "  OBDLink MX+  ",
            "language": " NL ",
            "speedUnit": " MPS ",
            "sensorsByMac": {
                "11:22:33:44:55:66": {
                    "name": "Rear Left Wheel",
                    "location_code": "rear_left_wheel",
                },
                "bad-mac": {"name": "bad", "location_code": "rear_right_wheel"},
            },
        }
    )

    db = HistoryDB(tmp_path / "history.db")
    write_raw_settings_snapshot(db, raw)
    assert db.settings_store().load() is None
