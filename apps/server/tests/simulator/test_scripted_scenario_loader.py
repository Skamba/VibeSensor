from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from vibesensor.simulator.scripted_scenarios import (
    PhaseOverride,
    PhasePulse,
    ScenarioPhase,
    ScriptedScenario,
    ScriptedScenarioDataError,
    load_scripted_scenarios,
)

_SCENARIO: dict[str, Any] = {
    "name": "steady",
    "description": "",
    "phases": [
        {
            "name": "hold",
            "duration_s": 5.0,
            "speed_start_kmh": 40.0,
            "speed_end_kmh": 40.0,
            "overrides": [
                {
                    "target": "front-left",
                    "profile_name": "wheel_mild_imbalance",
                    "scene_gain": 0.8,
                    "scene_noise_gain": 1.0,
                    "amp_scale": 1.0,
                    "noise_scale": 1.02,
                }
            ],
            "pulses": [{"at_s": 1.0, "target": "front-left", "strength": 0.2}],
        }
    ],
}


def _load(resource_dir: Path, scenario: dict[str, Any]) -> dict[str, ScriptedScenario]:
    for name, payload in (("index", {"scenarios": ["steady"]}), ("steady", scenario)):
        path = resource_dir / f"{name}.yaml"
        path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")
    return load_scripted_scenarios(resource_dir)


def test_a_scenario_reads_as_its_yaml_file_says(tmp_path: Path) -> None:
    (scenario,) = _load(tmp_path, _SCENARIO).values()

    override = PhaseOverride("front-left", "wheel_mild_imbalance", 0.8, 1.0, 1.0, 1.02)
    pulse = PhasePulse(at_s=1.0, target="front-left", strength=0.2)
    assert scenario.phases == (
        ScenarioPhase("hold", 5.0, 40.0, 40.0, (override,), pulses=(pulse,)),
    )


@pytest.mark.parametrize(
    ("scenario", "message"),
    [
        pytest.param(
            _SCENARIO | {"name": "other"}, "must declare name 'steady'", id="file-of-another-name"
        ),
        pytest.param(_SCENARIO | {"phases": []}, "at least 1 item", id="no-phases"),
        pytest.param(
            _SCENARIO | {"phases": [_SCENARIO["phases"][0] | {"overrides": []}]},
            "at least 1 item",
            id="phase-without-overrides",
        ),
        pytest.param(
            _SCENARIO | {"phases": [_SCENARIO["phases"][0] | {"speed": 3}]},
            "phases.0.speed",
            id="unknown-field",
        ),
    ],
)
def test_a_broken_scenario_is_refused(
    tmp_path: Path, scenario: dict[str, Any], message: str
) -> None:
    with pytest.raises(ScriptedScenarioDataError, match=message):
        _load(tmp_path, scenario)


def test_bundled_guided_scenarios_mark_sweep_hold_and_neutral_coast_down() -> None:
    scenarios = load_scripted_scenarios()

    for name in ("guided-wheel-coastdown", "guided-engine-coastdown"):
        phases = scenarios[name].phases
        assert [phase.guided_phase for phase in phases] == ["sweep", "hold", "coast_down"]
        assert phases[-1].speed_end_kmh < phases[-1].speed_start_kmh
    engine_coast = scenarios["guided-engine-coastdown"].phases[-1]
    assert "engine_order" not in {override.profile_name for override in engine_coast.overrides}
