"""VibeSensor simulator package.

Module layout:
- ``sim_sensor.py``: pure simulated sensor state and frame generation
- ``sim_scene.py``: pure multi-sensor road-scene mutation logic
- ``scripted_scenarios.py``: the scripted drives, read from YAML, and how a phase is applied
- ``scripted_run.py``: drives a scripted scenario in real time
- ``sim_runtime.py``: asyncio UDP protocols and runtime loops
- ``sim_sender.py``: CLI entry point and top-level orchestration
"""
