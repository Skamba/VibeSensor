import { signal } from "@preact/signals";

import { lang, numberFormat, t } from "./i18n";

/** `n` with exactly `digits` decimals in the active language ("3.08", nl "3,08"); no grouping. */
export function fmt(n: number, digits = 2): string {
  if (typeof n !== "number" || !Number.isFinite(n)) return "--";
  return numberFormat(lang.value, {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
    useGrouping: false,
  }).format(n);
}

/** A whole number in the active language, grouped ("12,345", nl "12.345"). */
export function formatInt(value: number): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return "--";
  return numberFormat(lang.value).format(Math.round(value));
}

export function yesNo(value: boolean): string {
  return t(value ? "yes_no.yes" : "yes_no.no");
}

/** An amplitude in mg as the report writes it: no grouping, two significant digits under 10 mg. */
export function formatMg(mg: number): string {
  return fmt(mg, mg < 1 ? 2 : mg < 10 ? 1 : 0);
}

const pad2 = (value: number) => String(value).padStart(2, "0");

/** Local "YYYY-MM-DD HH:MM:SS" in every language, as the PDF report writes it. */
function formatDateTime(date: Date, invalidText: string): string {
  if (!Number.isFinite(date.getTime())) {
    return invalidText;
  }
  const day = `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())}`;
  const time = `${pad2(date.getHours())}:${pad2(date.getMinutes())}:${pad2(date.getSeconds())}`;
  return `${day} ${time}`;
}

export function fmtTs(iso: string): string {
  return formatDateTime(new Date(iso), "--");
}

/** A short local date and time for a title: "7 Oct 17:53" ("7 okt 17:53"),
 * with the year only when it is not this year. */
export function fmtShortTs(iso: string, now = new Date()): string {
  const date = new Date(iso);
  if (!Number.isFinite(date.getTime())) return "--";
  const month = new Intl.DateTimeFormat(lang.value, { month: "short" })
    .format(date)
    .replace(/\.$/, "");
  const year =
    date.getFullYear() === now.getFullYear() ? "" : ` ${date.getFullYear()}`;
  const time = `${pad2(date.getHours())}:${pad2(date.getMinutes())}`;
  return `${date.getDate()} ${month}${year} ${time}`;
}

export function formatEpochTimestamp(epoch: number | null | undefined): string {
  return formatDateTime(new Date((epoch ?? Number.NaN) * 1000), "—");
}

export type SpeedUnit = "kmh" | "mps";

/** The display unit for speeds; reading it inside a render or computed subscribes. */
export const speedUnit = signal<SpeedUnit>("kmh");

/** The display unit's label (km/h, m/s). */
export function speedUnitText(): string {
  return t(`speed.unit.${speedUnit.value}`);
}

/** A speed given in km/h, expressed in the display unit. */
export function kmhInUnit(speedKmh: number): number {
  return speedUnit.value === "mps" ? speedKmh / 3.6 : speedKmh;
}

/** A speed given in km/h as text in the display unit ("85 km/h", "23.6 m/s"). */
export function formatSpeed(
  speedKmh: number | null | undefined,
  digits: number,
): string {
  if (typeof speedKmh !== "number" || !Number.isFinite(speedKmh)) {
    return "--";
  }
  return `${fmt(kmhInUnit(speedKmh), digits)} ${speedUnitText()}`;
}

/** A km/h speed range in the display unit ("60–110 km/h"); null when an end is unknown. */
export function formatSpeedRange(
  lowKmh: number | null | undefined,
  highKmh: number | null | undefined,
): string | null {
  if (
    typeof lowKmh !== "number" ||
    typeof highKmh !== "number" ||
    !Number.isFinite(lowKmh) ||
    !Number.isFinite(highKmh)
  ) {
    return null;
  }
  const low = fmt(kmhInUnit(lowKmh), 0);
  const high = fmt(kmhInUnit(highKmh), 0);
  // A steady run (or one that rounds to one value) reads "50 km/h", not "50–50".
  return `${low === high ? low : `${low}–${high}`} ${speedUnitText()}`;
}
