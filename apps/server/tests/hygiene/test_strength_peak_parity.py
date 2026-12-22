"""The recorder turns the FFT loop's peak dicts into the domain's ``StrengthPeak``s by name."""

from __future__ import annotations

import dataclasses

from vibesensor.domain.strength_metrics import StrengthPeak
from vibesensor.dsp.vibration_strength import StrengthPeak as LiveStrengthPeak
from vibesensor.recording.strength_peak_codec import StoredPeak


def test_every_kind_of_peak_has_the_same_fields() -> None:
    names = {field.name for field in dataclasses.fields(StrengthPeak)}

    assert names == LiveStrengthPeak.__required_keys__ | LiveStrengthPeak.__optional_keys__
    assert names == set(StoredPeak.__struct_fields__)
