"""Page 2: the measurements, the car references, and the request for a workshop."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from vibesensor.recording.run_schema import RunMetadata
from vibesensor.report.car_references import car_references, rpm_fact, tire_size
from vibesensor.report.coverage import found_nothing, unexplained_vibration
from vibesensor.report.felt import FeltRow, felt_table
from vibesensor.report.i18n import speed_in_unit
from vibesensor.report.source_checks import checked_anything, ruled_out_lines
from vibesensor.report.wording import Fact, Wording
from vibesensor.summary.contracts import AnalysisSummary
from vibesensor.summary.diagnosis_contracts import (
    DiagnosisPayload,
    LocationAmplitudeRow,
    OrderFindingRow,
)

__all__ = [
    "MechanicPage",
    "SpectrumChart",
    "SpeedChart",
    "mechanic_page",
    "run_speeds",
]

_SPEED_SWEEP_MIN_KMH = 30.0
_MAX_SPEED_SERIES = 4
_MAX_AMPLITUDE_ROWS = 8  # strongest first; keeps the workshop page on one sheet
_SPEED_SOURCE_KEYS = {
    "gps": "SPEED_SOURCE_GPS",
    "obd2": "SPEED_SOURCE_OBD",
    "manual": "SPEED_SOURCE_MANUAL",
    "fallback_manual": "SPEED_SOURCE_FALLBACK_MANUAL",
    # The live source the user chose never gave a speed during the run.
    "gps_unaligned": "SPEED_SOURCE_GPS_NO_SPEED",
    "obd2_unaligned": "SPEED_SOURCE_OBD_NO_SPEED",
}
# Speeds entered by hand (the analysis's ``speed_typed_in``); reports never import analysis.
_TYPED_IN_SPEED_SOURCES = frozenset({"manual", "fallback_manual"})
_SHOP_KEYS = {
    "WHEEL": (
        "SHOP_TIRE_BALANCE",
        "SHOP_TIRE_ROAD_FORCE",
        "SHOP_TIRE_MATCH",
        "SHOP_TIRE_RUNOUT",
    ),
    "DRIVELINE": ("SHOP_DRIVELINE_RUNOUT", "SHOP_DRIVELINE_ANGLES", "SHOP_DRIVELINE_ORDERS"),
    "ENGINE": ("SHOP_ENGINE_MOUNTS", "SHOP_ENGINE_ORDERS", "SHOP_ENGINE_MISFIRE"),
    "MOTOR": ("SHOP_MOTOR_MOUNTS", "SHOP_MOTOR_BALANCE", "SHOP_MOTOR_ORDERS"),
    "BRAKES": ("SHOP_BRAKES_RUNOUT", "SHOP_BRAKES_THICKNESS", "SHOP_BRAKES_HUB"),
}
_DRIVELINE_SHOP_KEYS = {
    "front_drive": ("SHOP_DRIVELINE_FRONT_DIFF",),
    "front_drive_awd": ("SHOP_DRIVELINE_FRONT_PROPSHAFT",),
    "propshaft_rear": (
        "SHOP_DRIVELINE_RUNOUT",
        "SHOP_DRIVELINE_ANGLES",
        "SHOP_DRIVELINE_REAR_DIFF",
    ),
}


@dataclass(frozen=True, slots=True)
class WorksheetRow:
    order: str
    frequency: str
    speeds: str
    phases: str
    present: str
    location: str
    level: str
    diagnosed: bool


@dataclass(frozen=True, slots=True)
class AmplitudeRow:
    location: str
    amplitude: str
    ratio: str
    strongest: bool


@dataclass(frozen=True, slots=True)
class SpectrumMarker:
    """One order's frequency on the spectrum; the firing order is labelled as such."""

    code: str
    hz: float
    label: str


@dataclass(frozen=True, slots=True)
class SpectrumChart:
    title: str
    floor_label: str
    floor_mg: float | None
    peaks: tuple[tuple[float, float], ...]
    markers: tuple[SpectrumMarker, ...]
    highlight: str | None
    x_max_hz: float


@dataclass(frozen=True, slots=True)
class SpeedSeries:
    label: str
    # (speed in the chart's unit, amplitude in mg)
    points: tuple[tuple[float, float], ...]
    strongest: bool


@dataclass(frozen=True, slots=True)
class SpeedChart:
    title: str
    series: tuple[SpeedSeries, ...]
    speed_unit: str


@dataclass(frozen=True, slots=True)
class MechanicPage:
    """Page 2: conditions, worksheet, per-location amplitudes, charts, ruled out, shop request."""

    title: str
    conditions_title: str
    conditions: tuple[Fact, ...]
    worksheet_title: str
    worksheet_header: tuple[str, ...]
    worksheet: tuple[WorksheetRow, ...]
    worksheet_empty: str | None
    # The causes by their level where the occupants sit; no title: nothing to show.
    felt_title: str | None
    felt_header: tuple[str, ...]
    felt: tuple[FeltRow, ...]
    felt_note: str | None
    amplitude_title: str
    amplitude_header: tuple[str, str, str]
    amplitudes: tuple[AmplitudeRow, ...]
    # Under a no-fault run's table: its levels are the road's, not a vibration found.
    amplitude_note: str | None
    spectrum: SpectrumChart | None
    speed_chart: SpeedChart | None
    ruled_out_title: str
    ruled_out: tuple[str, ...]
    shop_title: str
    shop: tuple[str, ...]


def mechanic_page(words: Wording, analysis: AnalysisSummary, metadata: RunMetadata) -> MechanicPage:
    diagnosis = analysis["diagnosis"]
    order_code = diagnosis["order_code"]
    felt_title, felt_header, felt_rows, felt_note = felt_table(words, diagnosis)
    return MechanicPage(
        title=words.t("PAGE2_TITLE"),
        conditions_title=words.t("CONDITIONS_TITLE"),
        conditions=_conditions(words, analysis, metadata),
        worksheet_title=words.t("WORKSHEET_TITLE"),
        worksheet_header=tuple(
            words.t(key)
            for key in (
                "WS_ORDER",
                "WS_FREQUENCY",
                "WS_SPEEDS",
                "WS_PHASES",
                "WS_PRESENT",
                "WS_LOCATION",
                "WS_LEVEL",
            )
        ),
        worksheet=tuple(
            _worksheet_row(words, row, diagnosed=row["finding_id"] == diagnosis["finding_id"])
            for row in diagnosis["order_findings"]
        ),
        worksheet_empty=_worksheet_empty(words, diagnosis),
        felt_title=felt_title,
        felt_header=felt_header,
        felt=felt_rows,
        felt_note=felt_note,
        amplitude_title=(
            words.t("AMPLITUDE_TITLE_ORDER", order=order_code)
            if diagnosis["amplitude_basis"] == "order" and order_code
            else words.t("AMPLITUDE_TITLE_OVERALL")
        ),
        amplitude_header=(words.t("AMP_LOCATION"), words.t("AMP_LEVEL"), words.t("AMP_RATIO")),
        amplitudes=tuple(
            _amplitude_row(words, row, first=index == 0)
            for index, row in enumerate(diagnosis["location_amplitudes"][:_MAX_AMPLITUDE_ROWS])
        ),
        amplitude_note=(
            words.t("AMPLITUDE_NOTE_ROAD")
            if found_nothing(diagnosis) and diagnosis["location_amplitudes"]
            else None
        ),
        spectrum=_spectrum(words, diagnosis),
        speed_chart=_speed_chart(words, diagnosis),
        ruled_out_title=words.t("RULED_OUT_TITLE"),
        ruled_out=ruled_out_lines(words, diagnosis),
        shop_title=words.t("SHOP_TITLE"),
        shop=_shop(words, diagnosis),
    )


def _conditions(
    words: Wording, analysis: AnalysisSummary, metadata: RunMetadata
) -> tuple[Fact, ...]:
    """The car references and how the run was driven."""
    diagnosis = analysis["diagnosis"]
    conditions = diagnosis["conditions"]
    unknown = words.t("VALUE_UNKNOWN")
    speed_key = _SPEED_SOURCE_KEYS.get(conditions["speed_source"] or "")
    phase_shares = sorted(
        analysis["phase_info"]["phase_pcts"].items(), key=lambda item: item[1], reverse=True
    )
    phases = ", ".join(
        words.t("PHASE_SHARE", phase=words.phase(phase), share=words.share(share / 100.0))
        for phase, share in phase_shares
        if share >= 1.0
    )
    sensors = ", ".join(words.location(location) for location in analysis["sensor_locations"])
    speeds = analysis["speed_stats"]
    # Without live speed every second is "unknown speed": the speeds row says why.
    no_speed = speeds["min_kmh"] is None or speeds["max_kmh"] is None
    return (
        *car_references(words, conditions, size=tire_size(metadata), name_axle=True),
        Fact(words.t("COND_SPEED_SOURCE"), words.t(speed_key) if speed_key else unknown),
        *rpm_fact(words, conditions),
        Fact(words.t("HEADER_SPEEDS"), run_speeds(words, analysis)),
        *(() if no_speed else (Fact(words.t("COND_PHASES"), phases or unknown),)),
        Fact(words.t("COND_GUIDED"), _guided_steps(words, diagnosis)),
        Fact(words.t("COND_SENSORS"), sensors or unknown),
    )


def run_speeds(words: Wording, analysis: AnalysisSummary) -> str:
    """The run's speed range, or that it had no live speed at all."""
    speeds = analysis["speed_stats"]
    low, high = speeds["min_kmh"], speeds["max_kmh"]
    if low is None or high is None:
        return words.t("SPEEDS_NO_LIVE_SPEED")
    return words.speed_range(low, high)


def _guided_steps(words: Wording, diagnosis: DiagnosisPayload) -> str:
    """The guided steps done, then those tapped that the drive's speed does not show."""

    def names(phases: Sequence[str]) -> str:
        return ", ".join(words.t(f"GUIDED_{phase.upper()}") for phase in phases)

    done = names(diagnosis["guided_phases"])
    undetected = diagnosis.get("guided_phases_undetected", [])
    if undetected:
        # A typed-in speed never changes, so no step can show in it: say so
        # rather than suggest the steps were driven wrong.
        typed_in = diagnosis["conditions"]["speed_source"] in _TYPED_IN_SPEED_SOURCES
        key = "GUIDED_NOT_CHECKABLE_MANUAL" if typed_in else "GUIDED_UNDETECTED"
        missing = words.t(key, steps=names(undetected))
        return f"{done}; {missing}" if done else f"{missing[:1].upper()}{missing[1:]}"
    return done or words.t("GUIDED_NONE")


def _worksheet_row(words: Wording, row: OrderFindingRow, *, diagnosed: bool) -> WorksheetRow:
    code = row["order_code"]
    hz, speed = row["frequency_hz"], row["reference_speed_kmh"]
    presence = row["presence_ratio"]
    return WorksheetRow(
        order=f"{code} - {words.order_text(code)}",
        frequency=(
            f"{words.hz(hz)} @ {words.speed(speed)}"
            if hz is not None and speed is not None
            else words.t("VALUE_UNKNOWN")
        ),
        speeds=words.speed_range(row["speed_min_kmh"], row["speed_max_kmh"]),
        phases=", ".join(words.phase(phase) for phase in row["phases"]) or "-",
        present=words.share(presence) if presence is not None else "-",
        location=words.location(row["location"]),
        level=words.t(f"LEVEL_{row['confidence_level'].upper()}"),
        diagnosed=diagnosed,
    )


def _worksheet_empty(words: Wording, diagnosis: DiagnosisPayload) -> str | None:
    if diagnosis["order_findings"]:
        return None
    if diagnosis["verdict"] != "no_fault" and diagnosis["frequency_hz"] is not None:
        return words.t(words.driveline_key("WS_PEAK_ONLY"), hz=words.hz(diagnosis["frequency_hz"]))
    if any(check["reason"] == "faint_only" for check in diagnosis["source_checks"]):
        return words.t("WS_FAINT_ONLY")
    return words.t("WS_NONE_EV" if words.electric else words.driveline_key("WS_NONE"))


def _amplitude_row(words: Wording, row: LocationAmplitudeRow, *, first: bool) -> AmplitudeRow:
    # 0 mg: the order did not reach this sensor, and the dB only reflects the floor.
    amplitude = row["amplitude_mg"] or None
    db, ratio = row["db_above_floor"], row["ratio_to_strongest"]
    if amplitude is None:
        text = words.t("AMP_NOT_DETECTED")
    elif db is not None:
        text = f"{words.mg(amplitude)} ({words.num(db)} dB)"
    else:
        text = words.mg(amplitude)
    return AmplitudeRow(
        location=words.location(row["location"]),
        amplitude=text,
        ratio=words.ratio(ratio) if ratio is not None and amplitude is not None else "-",
        strongest=first and amplitude is not None,
    )


def _spectrum(words: Wording, diagnosis: DiagnosisPayload) -> SpectrumChart | None:
    spectrum = diagnosis["spectrum"]
    if spectrum is None or not spectrum["peaks"]:
        return None
    firing = words.firing_code()
    markers = tuple(
        SpectrumMarker(
            code=code,
            hz=hz,
            label=f"{code} {words.t('SPECTRUM_FIRING')}" if code == firing else code,
        )
        for code, hz in sorted(spectrum["order_markers"].items(), key=lambda item: item[1])
    )
    # The chart reaches the first orders and every engine order the run tested;
    # P2 shows when it falls inside.
    top_hz = max(
        [peak["hz"] for peak in spectrum["peaks"]]
        + [
            marker.hz
            for marker in markers
            if marker.code in {"T1", "T2", "P1", "E1", "E2"} or marker.code in words.engine_roles
        ]
    )
    return SpectrumChart(
        title=words.t(
            "SPECTRUM_TITLE",
            location=words.location(spectrum["location"]),
            speeds=words.speed_range(spectrum["speed_min_kmh"], spectrum["speed_max_kmh"]),
        ),
        floor_label=words.t("SPECTRUM_FLOOR"),
        floor_mg=spectrum["floor_mg"],
        peaks=tuple((peak["hz"], peak["amplitude_mg"]) for peak in spectrum["peaks"]),
        markers=markers,
        highlight=diagnosis["order_code"],
        x_max_hz=min(200.0, top_hz * 1.15),
    )


def _speed_chart(words: Wording, diagnosis: DiagnosisPayload) -> SpeedChart | None:
    points = diagnosis["amplitude_vs_speed"]
    speeds = [point["speed_kmh"] for point in points]
    if not speeds or max(speeds) - min(speeds) < _SPEED_SWEEP_MIN_KMH:
        return None
    order = [row["location"] for row in diagnosis["location_amplitudes"]]
    by_location: dict[str, list[tuple[float, float]]] = {}
    for point in points:
        by_location.setdefault(point["location"], []).append(
            (speed_in_unit(point["speed_kmh"], words.speed_unit), point["amplitude_mg"])
        )
    ranked = sorted(by_location, key=lambda loc: order.index(loc) if loc in order else len(order))
    return SpeedChart(
        title=words.t("SPEED_CHART_TITLE", order=diagnosis["order_code"] or ""),
        series=tuple(
            SpeedSeries(
                label=words.location(location),
                points=tuple(sorted(by_location[location])),
                strongest=index == 0,
            )
            for index, location in enumerate(ranked[:_MAX_SPEED_SERIES])
        ),
        speed_unit=words.speed_unit_label,
    )


def _shop(words: Wording, diagnosis: DiagnosisPayload) -> tuple[str, ...]:
    """What to ask the workshop to do."""
    if diagnosis["verdict"] == "no_fault":
        if not checked_anything(diagnosis):
            return (words.t("SHOP_NOT_CHECKED"),)
        unexplained = unexplained_vibration(diagnosis)
        if unexplained is not None:
            return (words.t("SHOP_UNEXPLAINED", location=words.location(unexplained["location"])),)
        return (words.t("SHOP_NO_FAULT"),)
    if diagnosis["verdict"] == "weak_evidence":
        return (words.t("SHOP_WEAK"),)
    key = words.source_key(diagnosis["source"])
    if key is None:
        return (words.t("SHOP_OTHER", zone=words.zone(diagnosis)),)
    lines = [_shop_line(words, line) for line in _shop_keys(key, diagnosis)]
    if diagnosis["order_code"] == "T2":
        lines.append(words.t("SHOP_TIRE_T2"))
    alternative = diagnosis.get("alternative")
    if alternative is not None:
        other = alternative["order_code"]
        lines.insert(0, words.t("SHOP_HEDGE", code=diagnosis["order_code"], other=other))
    return tuple(lines)


def _shop_line(words: Wording, key: str) -> str:
    """One shop line; the engine-order comparison names a known engine's firing order."""
    firing = words.firing_code()
    if key == "SHOP_ENGINE_ORDERS" and firing is not None:
        return words.t("SHOP_ENGINE_ORDERS_PROFILE", firing=firing, engine=words.engine_name())
    return words.t(key)


def _shop_keys(key: str, diagnosis: DiagnosisPayload) -> tuple[str, ...]:
    """The shop lines; a driveline fault's follow its parts, the likelier first."""
    parts = diagnosis.get("driveline_parts", ())
    if key != "DRIVELINE" or not parts:
        return _SHOP_KEYS[key]
    if "propshaft_rear" in parts:
        shop_parts = ["front_drive_awd" if part == "front_drive" else part for part in parts]
        orders = "SHOP_DRIVELINE_ORDERS"
    else:
        shop_parts, orders = list(parts), "SHOP_DRIVELINE_ORDERS_NO_PROPSHAFT"
    return (*(line for part in shop_parts for line in _DRIVELINE_SHOP_KEYS[part]), orders)
