"""Behavior tests for history export flattening."""

from __future__ import annotations

import json

from vibesensor.history.exports import (
    flatten_for_csv as _flatten_for_csv,
)
from vibesensor.history.exports import (
    serialize_run_details_json as _serialize_run_details_json,
)


class TestFlattenForCSV:
    """Cover CSV flattening for nested known fields and omission of unknown extras."""

    def test_nested_dict_serialised_as_json(self) -> None:
        row = {"top_peaks": [{"hz": 30, "amp": 0.1}], "accel_x_g": 0.5}
        flat = _flatten_for_csv(row)
        assert isinstance(flat["top_peaks"], str)
        parsed = json.loads(flat["top_peaks"])
        assert parsed == [{"hz": 30, "amp": 0.1}]
        assert flat["accel_x_g"] == 0.5

    def test_nested_values_with_non_finite_numbers_become_valid_json(self) -> None:
        row = {"top_peaks": [{"hz": 30, "amp": float("nan")}], "accel_x_g": 0.5}
        flat = _flatten_for_csv(row)
        assert json.loads(flat["top_peaks"]) == [{"hz": 30, "amp": None}]

    def test_unknown_keys_are_dropped(self) -> None:
        row = {"accel_x_g": 1.0, "custom_field": "hello", "another": 42}
        assert _flatten_for_csv(row) == {"accel_x_g": 1.0}

    def test_known_scalar_keys_pass_through_unchanged(self) -> None:
        row = {"accel_x_g": 1.0, "speed_kmh": 80.0}
        assert _flatten_for_csv(row) == row

    def test_empty_row(self) -> None:
        assert _flatten_for_csv({}) == {}


def test_serialize_run_details_json_returns_pretty_sorted_text() -> None:
    result = _serialize_run_details_json(
        {"z": 2, "analysis": {"score": float("nan")}},
        sample_count=3,
        run_id="run-1",
    )

    assert result.splitlines()[1].strip() == '"analysis": {'
    assert json.loads(result) == {
        "analysis": {"score": None},
        "sample_count": 3,
        "z": 2,
    }
