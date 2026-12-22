"""OrderMatchObservation invariants."""

from __future__ import annotations

import pytest

from vibesensor.domain.order_match import OrderMatchObservation


class TestOrderMatchObservation:
    @pytest.mark.parametrize(
        ("overrides", "message"),
        [
            pytest.param({"predicted_hz": 0.0}, "predicted_hz", id="zero-predicted"),
            pytest.param({"rel_error": -0.1}, "rel_error", id="negative-rel-error"),
        ],
    )
    def test_invalid_frequency_contract_rejected(
        self,
        overrides: dict[str, float],
        message: str,
    ) -> None:
        payload = {
            "predicted_hz": 100.0,
            "matched_hz": 100.0,
            "rel_error": 0.0,
            "amp": 1.0,
        }
        payload.update(overrides)
        with pytest.raises(ValueError, match=message):
            OrderMatchObservation(
                predicted_hz=payload["predicted_hz"],
                matched_hz=payload["matched_hz"],
                rel_error=payload["rel_error"],
                amp=payload["amp"],
                location="front_left",
            )
