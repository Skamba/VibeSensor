"""How the report words numbers, places, orders and causes, for one run and reader."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from vibesensor.domain.engine_profile import EngineProfilePayload
from vibesensor.domain.locations import location_code_for_label
from vibesensor.report.i18n import (
    PHASE_I18N_KEYS,
    format_speed,
    normalize_lang,
    speed_in_unit,
    speed_unit_label,
    tr_text,
)
from vibesensor.summary.contracts import AnalysisSummary
from vibesensor.summary.diagnosis_contracts import DiagnosisPayload

__all__ = ["SHAFT_ORDER_CODES", "Fact", "Wording", "wording_for"]

_NBSP = "\u00a0"
_SOURCE_KEYS = {
    "wheel/tire": "WHEEL",
    "driveline": "DRIVELINE",
    "engine": "ENGINE",
    "brakes": "BRAKES",
}
_ZONE_KEYS = frozenset(
    {
        "front_left_wheel",
        "front_right_wheel",
        "rear_left_wheel",
        "rear_right_wheel",
        "front_axle",
        "rear_axle",
        "all_wheels",
        "engine_bay",
        "driveshaft_tunnel",
        "transmission",
    }
)
# The speeds the test-drive tips name (the guided test's sweep and firm stops).
_BRAKE_TEST_FROM_KMH = 100.0
_BRAKE_TEST_TO_KMH = 40.0
_SWEEP_FROM_KMH = 50.0
_SWEEP_TO_KMH = 120.0
# An EV's motor turns at the driveshaft order (wheel speed x reduction ratio), so
# the driveline family reads as the motor and P1/P2 as motor revolutions.
SHAFT_ORDER_CODES = frozenset({"P1", "P2"})
# A car without a propshaft (front-wheel drive, e-AWD hybrid) has its own
# driveline wording: the gearbox output shaft turns at P1/P2 (wheel speed x
# final drive); its drive shafts turn at wheel speed.
_NO_PROPSHAFT_KEYS = frozenset(
    {
        "ALT_DRIVELINE",
        "ORDER_P1",
        "ORDER_P2",
        "RULED_OUT_DRIVELINE",
        "WS_NONE",
        "WS_PEAK_ONLY",
        "WEAK_NARROW_SPEED",
    }
)
# An engine order's own wording and next step, by why the engine excites it
# (domain/engine_profile.py); the firing rhythm comes first.
_ENGINE_ROLE_ORDER = ("firing", "imbalance")


@dataclass(frozen=True, slots=True)
class Fact:
    label: str
    value: str


@dataclass(frozen=True, slots=True)
class Wording:
    lang: str
    # A battery-electric car: "motor" wording, no engine, no neutral coast-down.
    electric: bool = False
    # An engined car without a propshaft: drive-shaft wording for the driveline.
    no_propshaft: bool = False
    # An engined car whose drive layout was not given: the propshaft wording, hedged.
    layout_unknown: bool = False
    # The user's speed unit: "kmh" or "mps".
    speed_unit: str = "kmh"
    # The engine's layout and cylinders, when known, and why it excites each
    # engine order the run tested (by order code).
    engine: EngineProfilePayload | None = None
    engine_roles: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    def t(self, key: str, **kwargs: object) -> str:
        return tr_text(self.lang, key, **kwargs)

    def t_or(self, key: str, fallback: str) -> str:
        text = self.t(key)
        return fallback if text == key else text

    def num(self, value: float, digits: int = 0) -> str:
        text = f"{value:.{digits}f}"
        return text.replace(".", ",") if self.lang == "nl" else text

    def hz(self, value: float) -> str:
        return f"{self.num(value, 1)}{_NBSP}Hz"

    def mg(self, value: float) -> str:
        return f"{self.num(value, 1 if value < 10 else 0)}{_NBSP}mg"

    @property
    def speed_unit_label(self) -> str:
        return speed_unit_label(self.speed_unit, self.lang)

    def speed_number(self, kmh: float) -> str:
        """A speed given in km/h, as a whole number in the user's unit."""
        return self.num(speed_in_unit(kmh, self.speed_unit))

    def speed(self, kmh: float) -> str:
        """A speed given in km/h, in the user's unit ("85 km/h", "24 m/s")."""
        return format_speed(kmh, self.speed_unit, self.lang)

    def test_speeds(self) -> dict[str, str]:
        """The speeds the test-drive tips name, in the user's unit."""
        return {
            "brake_from": self.speed(_BRAKE_TEST_FROM_KMH),
            "brake_to": self.speed(_BRAKE_TEST_TO_KMH),
            "sweep_from": self.speed_number(_SWEEP_FROM_KMH),
            "sweep_to": self.speed(_SWEEP_TO_KMH),
        }

    def share(self, ratio: float) -> str:
        return f"{self.num(100.0 * ratio)}{_NBSP}%"

    def ratio(self, ratio: float) -> str:
        if ratio >= 10:
            return f"{self.num(ratio)}x"
        if ratio >= 0.1:
            return f"{self.num(ratio, 1)}x"
        return f"{self.num(ratio, 3 if ratio < 0.01 else 2)}x"

    def location(self, label: str | None) -> str:
        if not label:
            return self.t("VALUE_UNKNOWN")
        code = location_code_for_label(label)
        return self.t(f"LOC_{code.upper()}") if code else label

    def zone(self, diagnosis: DiagnosisPayload) -> str:
        """Noun phrase for where to look (``the front-left wheel``, ``the engine bay``)."""
        zone = diagnosis["zone"]
        if diagnosis["source"] == "wheel/tire" and zone in {"front_axle", "rear_axle"}:
            return self.t(f"WHEELS_{zone.upper()}")
        if diagnosis["source"] == "brakes":
            axle = zone in {"front_axle", "rear_axle"}
            return self.t(f"BRAKE_DISCS_{zone.upper()}" if axle and zone else "BRAKE_DISCS")
        if self.electric and zone == "driveshaft_tunnel":
            # An EV has no propshaft: a motor order no axle dominates is the drive unit.
            return self.t("ZONE_DRIVE_UNIT_EV")
        if zone in _ZONE_KEYS:
            return self.t(f"ZONE_{zone.upper()}")
        if zone:
            # Another mounting point (a seat, the boot): the location it names.
            return self.t_or(f"LOC_{zone.upper()}", self.location(diagnosis["location"]))
        return self.location(diagnosis["location"])

    def source_key(self, source: str | None) -> str | None:
        """Catalog stem of a source family; an EV's driveline order is its motor."""
        key = _SOURCE_KEYS.get(source or "")
        return "MOTOR" if self.electric and key == "DRIVELINE" else key

    def order_key(self, code: str) -> str:
        """Catalog key of an order code's plain wording (P1/P2 turn the motor on an EV)."""
        if self.electric and code in SHAFT_ORDER_CODES:
            return f"ORDER_{code}_EV"
        return self.driveline_key(f"ORDER_{code}")

    def order_text(self, code: str) -> str:
        """An order code's plain wording; an engine order without its own: m times per turn."""
        key = self.order_key(code)
        text = self.t(key)
        if text == key and code.startswith("E"):
            times = float(code[1:])
            return self.t("ORDER_E_TIMES", times=self.num(times, 0 if times.is_integer() else 1))
        return text

    def engine_name(self) -> str | None:
        """The engine as a workshop names it (inline-6, V8); ``None`` when not known."""
        if self.engine is None:
            return None
        return self.t(f"ENGINE_{self.engine['layout'].upper()}", count=self.engine["cylinders"])

    def engine_role(self, code: str | None) -> str | None:
        """Why the known engine excites engine order *code*: firing, then imbalance."""
        if self.engine is None or code is None:
            return None
        roles = self.engine_roles.get(code, ())
        return next((role for role in _ENGINE_ROLE_ORDER if role in roles), None)

    def firing_code(self) -> str | None:
        """The known engine's firing order code (E3 for a six)."""
        if self.engine is None:
            return None
        return next(
            (code for code in self.engine_roles if self.engine_role(code) == "firing"), None
        )

    def driveline_key(self, key: str) -> str:
        """``key``, or its own wording for a car without a propshaft."""
        return f"{key}_NO_PROPSHAFT" if self.no_propshaft and key in _NO_PROPSHAFT_KEYS else key

    def phase(self, phase: str) -> str:
        key = PHASE_I18N_KEYS.get(phase)
        return self.t(key) if key else phase.replace("_", " ")

    def join(self, items: list[str]) -> str:
        """``a, b and c`` in the report language."""
        if len(items) < 2:
            return "".join(items)
        return self.t("LIST_AND", items=", ".join(items[:-1]), last=items[-1])

    def speed_range(self, low: float | None, high: float | None) -> str:
        if low is None or high is None:
            return self.t("VALUE_UNKNOWN")
        low_text, high_text = self.speed_number(low), self.speed_number(high)
        # A steady run reads "50 km/h", not "50–50 km/h".
        value = low_text if low_text == high_text else f"{low_text}–{high_text}"
        return f"{value}{_NBSP}{self.speed_unit_label}"


def wording_for(analysis: AnalysisSummary, lang: str | None, speed_unit: str) -> Wording:
    conditions = analysis["diagnosis"]["conditions"]
    electric = conditions["fuel_type"] == "EV"
    return Wording(
        normalize_lang(lang),
        electric=electric,
        no_propshaft=not electric and conditions.get("propshaft") is False,
        layout_unknown=not electric and conditions.get("drive_layout") is None,
        speed_unit=speed_unit,
        engine=None if electric else conditions.get("engine_profile"),
        engine_roles={
            row["code"]: tuple(row["roles"]) for row in conditions.get("engine_orders", [])
        },
    )
