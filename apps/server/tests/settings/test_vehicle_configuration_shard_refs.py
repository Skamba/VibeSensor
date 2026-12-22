"""Ref and default expansion of a car-library shard, as the loader applies it."""

from __future__ import annotations

import pytest

from vibesensor.settings._vehicle_configuration_shards import expand_shard_payload

_DEFINITIONS = {
    "notes": {"setup": "Setup note.", "row": "Row note."},
    "evidence_ref_sets": {"setup": ["source:setup"], "row": ["source:row"]},
    "tire_setups": {
        "staggered": {
            "front": "245/35R19",
            "rear": "275/30R19",
            "notes_ref": "setup",
            "evidence_refs_ref": "setup",
        },
    },
}


@pytest.mark.parametrize(
    "row",
    [
        {"notes_ref": "row", "evidence_refs_ref": "row", "setup_ref": "staggered"},
        {"setup_ref": "staggered", "notes_ref": "row", "evidence_refs_ref": "row"},
        {"setup_ref": "staggered", "notes": "Row note.", "evidence_refs": ["source:row"]},
    ],
    ids=["refs-first", "refs-last", "inline"],
)
def test_a_row_keeps_its_own_notes_over_its_tire_setups_wherever_they_stand(
    row: dict[str, object],
) -> None:
    [expanded] = expand_shard_payload({"definitions": _DEFINITIONS, "configurations": [row]})

    assert expanded == {
        "front": "245/35R19",
        "rear": "275/30R19",
        "notes": "Row note.",
        "evidence_refs": ["source:row"],
    }


def test_shard_defaults_fill_each_row_and_the_row_wins() -> None:
    rows = expand_shard_payload(
        {
            "defaults": {"brand": "Audi", "body": "Sedan"},
            "configurations": [{"model": "A4"}, {"model": "A5", "body": "Coupe"}],
        }
    )

    assert rows == [
        {"brand": "Audi", "body": "Sedan", "model": "A4"},
        {"brand": "Audi", "body": "Coupe", "model": "A5"},
    ]


@pytest.mark.parametrize(
    ("shard", "message"),
    [
        ([], "valid dictionary"),
        ({"configurations": ["row"]}, "configurations.0"),
        ({"defaults": [], "configurations": []}, "defaults"),
        ({"definitions": {"aliases": {}}, "configurations": []}, "definitions.aliases"),
        ({"definitions": {"notes": {"n": 1}}, "configurations": []}, "definitions.notes.n"),
        (
            {"definitions": {"evidence_ref_sets": {"e": ["a", 2]}}, "configurations": []},
            "definitions.evidence_ref_sets.e.1",
        ),
        (
            {"definitions": {"tire_setups": {"t": "205/55R16"}}, "configurations": []},
            "definitions.tire_setups.t",
        ),
        (
            {
                "definitions": {"notes": {"n": "x"}},
                "configurations": [{"note_ref": "n", "note": "y"}],
            },
            "note_ref conflicts with inline note",
        ),
        ({"configurations": [{"note_ref": "missing"}]}, "unknown note_ref"),
        ({"configurations": [{"setup_ref": "missing"}]}, "unknown setup_ref"),
    ],
)
def test_a_malformed_shard_is_refused_with_what_is_wrong(shard: object, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        expand_shard_payload(shard)
