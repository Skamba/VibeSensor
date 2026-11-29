"""A stand-in for ``SimSensor`` with only the scene and pulse state the scene code drives."""

from __future__ import annotations

import numpy as np


class FakeSimSensor:
    def __init__(self, name: str = "front-left", *, profile_name: str = "rough_road") -> None:
        self.name = name
        self.profile_name = profile_name
        self.scene_mode = ""
        self.scene_gain = 0.0
        self.scene_noise_gain = 0.0
        self.amp_scale = 0.0
        self.noise_scale = 0.0
        self.current_speed_kmh = 0.0
        self.bump_state = np.zeros(3, dtype=np.float32)
        self.pulses: list[float] = []

    def pulse(self, strength: float) -> None:
        self.pulses.append(strength)
        self.bump_state += np.asarray([strength, strength, strength], dtype=np.float32)
