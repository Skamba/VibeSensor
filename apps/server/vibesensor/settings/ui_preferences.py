"""Persisted UI language, speed unit and time zone."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from vibesensor.settings.settings_types import LanguageCode, SpeedUnitCode

if TYPE_CHECKING:
    from vibesensor.settings.settings_persistence import SettingsPersistence

__all__ = ["UiPreferencesService"]


class UiPreferencesService:
    """Read and change the language, speed-unit and time-zone preferences."""

    __slots__ = ("_settings",)

    def __init__(self, settings: SettingsPersistence) -> None:
        self._settings = settings

    @property
    def language(self) -> LanguageCode:
        return self._settings.state.language

    def set_language(self, value: str) -> LanguageCode:
        language = cast(LanguageCode, value.strip().lower())
        if language not in {"en", "nl"}:
            raise ValueError("language must be 'en' or 'nl'")
        with self._settings.lock:
            state = self._settings.state
            self._settings.commit(
                replace(state, language=language),
                action="set_language",
                before=state.language,
                after=language,
            )
        return language

    @property
    def speed_unit(self) -> SpeedUnitCode:
        return self._settings.state.speed_unit

    def set_speed_unit(self, value: str) -> SpeedUnitCode:
        unit = cast(SpeedUnitCode, value.strip().lower())
        if unit not in {"kmh", "mps"}:
            raise ValueError("speed_unit must be 'kmh' or 'mps'")
        with self._settings.lock:
            state = self._settings.state
            self._settings.commit(
                replace(state, speed_unit=unit),
                action="set_speed_unit",
                before=state.speed_unit,
                after=unit,
            )
        return unit

    @property
    def time_zone(self) -> str | None:
        return self._settings.state.time_zone

    def set_time_zone(self, value: str) -> str:
        """Store the user's IANA time zone; reports format run times in it."""
        if not _is_known_time_zone(value):
            raise ValueError(f"unknown IANA time zone: {value!r}")
        with self._settings.lock:
            state = self._settings.state
            # The browser reports its zone on every page load: save only a change.
            if state.time_zone != value:
                self._settings.commit(
                    replace(state, time_zone=value),
                    action="set_time_zone",
                    before=state.time_zone,
                    after=value,
                )
        return value


def _is_known_time_zone(value: str) -> bool:
    if not value or len(value) > 64:
        return False
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError):
        return False
    return True
