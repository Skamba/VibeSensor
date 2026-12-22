import { afterEach, describe, expect, test } from "vitest";
import {
  fmt,
  fmtShortTs,
  fmtTs,
  formatEpochTimestamp,
  formatSpeed,
  formatSpeedRange,
  speedUnit,
} from "../src/format";
import { setLanguage } from "../src/i18n";

afterEach(async () => {
  await setLanguage("en");
  speedUnit.value = "kmh";
});

describe("number formatting", () => {
  test("uses the active language's decimal separator, without grouping", async () => {
    expect(fmt(3.0812, 2)).toBe("3.08");
    expect(fmt(2.01, 3)).toBe("2.010");
    expect(fmt(2350.25, 1)).toBe("2350.3");
    expect(fmt(Number.NaN, 1)).toBe("--");
    await setLanguage("nl");
    // "2.010" would read as two thousand and ten in Dutch.
    expect(fmt(2.01, 3)).toBe("2,010");
    expect(fmt(3.0812, 2)).toBe("3,08");
    expect(fmt(2350.25, 1)).toBe("2350,3");
  });
});

describe("timestamp formatting helpers", () => {
  test("formats local time as the PDF does, in every language, and falls back for invalid values", async () => {
    // Local 2024-01-02 03:04:05, whatever the test machine's zone.
    const local = new Date(2024, 0, 2, 3, 4, 5);
    const iso = local.toISOString();

    expect(fmtTs(iso)).toBe("2024-01-02 03:04:05");
    expect(formatEpochTimestamp(local.getTime() / 1000)).toBe(
      "2024-01-02 03:04:05",
    );
    await setLanguage("nl");
    expect(fmtTs(new Date(2026, 9, 6, 14, 21, 50).toISOString())).toBe(
      "2026-10-06 14:21:50",
    );

    expect(fmtTs("")).toBe("--");
    expect(fmtTs("not-a-date")).toBe("--");
    expect(formatEpochTimestamp(null)).toBe("—");
    expect(formatEpochTimestamp(Number.NaN)).toBe("—");
    expect(formatEpochTimestamp(Number.POSITIVE_INFINITY)).toBe("—");
    expect(formatEpochTimestamp(Number.MAX_VALUE)).toBe("—");
  });
});

test("a run title's short date names the month in the language, and the year only when it differs", async () => {
  const now = new Date(2026, 9, 7, 18, 0, 0);
  const iso = new Date(2026, 9, 7, 17, 53, 12).toISOString();
  expect(fmtShortTs(iso, now)).toBe("7 Oct 17:53");
  await setLanguage("nl");
  expect(fmtShortTs(iso, now)).toBe("7 okt 17:53");
  const lastYear = new Date(2025, 2, 30, 8, 5).toISOString();
  expect(fmtShortTs(lastYear, now)).toBe("30 mrt 2025 08:05");
  expect(fmtShortTs("", now)).toBe("--");
  expect(fmtShortTs("not-a-date", now)).toBe("--");
});

describe("speed formatting helpers", () => {
  test("shows a km/h speed in the display unit", () => {
    expect(formatSpeed(36, 1)).toBe("36.0 km/h");
    expect(formatSpeed(null, 1)).toBe("--");
    expect(formatSpeed(undefined, 0)).toBe("--");
    expect(formatSpeed(Number.NaN, 0)).toBe("--");
    speedUnit.value = "mps";
    expect(formatSpeed(36, 1)).toBe("10.0 m/s");
    expect(formatSpeed(85, 0)).toBe("24 m/s");
  });

  test("shows a km/h range in the display unit, or null when an end is unknown", () => {
    expect(formatSpeedRange(60, 110)).toBe("60–110 km/h");
    expect(formatSpeedRange(50, 50)).toBe("50 km/h");
    expect(formatSpeedRange(49.8, 50.2)).toBe("50 km/h");
    expect(formatSpeedRange(null, 110)).toBeNull();
    expect(formatSpeedRange(60, undefined)).toBeNull();
    expect(formatSpeedRange(60, Number.POSITIVE_INFINITY)).toBeNull();
    speedUnit.value = "mps";
    expect(formatSpeedRange(36, 108)).toBe("10–30 m/s");
  });
});
