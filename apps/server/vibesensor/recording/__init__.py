"""Run recording: the ``RunRecorder`` lifecycle, sample flush, raw capture, and run metadata.

- :mod:`~vibesensor.recording.recorder` — ``RunRecorder``: starts, fills and stops runs.
- :mod:`~vibesensor.recording.active_run` — what is known about the run in memory.
- :mod:`~vibesensor.recording.persistence_writer` — history writes and their retries.
- :mod:`~vibesensor.recording.finalize_stages` — the steps that finish a stopped run.
- :mod:`~vibesensor.recording.raw_capture_writer` — raw-capture sidecar writer.
- :mod:`~vibesensor.recording.run_metadata` — persisted run-metadata codec.
"""
