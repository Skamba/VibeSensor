import { describe, expect, test } from "vitest";

import {
  amplitudeTicks,
  amplitudeToDb,
  chartRanges,
  closestIndex,
  dbToMg,
  frequencyTicks,
} from "../src/pages/spectrum/scale";
import {
  canTween,
  prepareFrame,
  type SeriesEntry,
  type SpectrumFrame,
  tweenDurationMs,
  tweenFrame,
} from "../src/pages/spectrum/spectrum_frame";
import { makeSensor, makeSpectrum } from "./live_fixtures";

function entry(id: string, values: number[]): SeriesEntry {
  return {
    id,
    label: id,
    color: "red",
    values,
    peakMg: 1,
    peakHz: 10,
    strengthDb: 1,
  };
}

const frame = (freqAxis: number[], ...entries: SeriesEntry[]) =>
  ({ freqAxis, entries }) satisfies SpectrumFrame;

describe("frame preparation", () => {
  test("puts every connected sensor's trace on the first one's frequency axis", () => {
    const prepared = prepareFrame(
      [
        makeSensor("off", { connected: false }),
        makeSensor("a"),
        makeSensor("silent"),
        makeSensor("b"),
      ],
      {
        off: makeSpectrum(),
        a: makeSpectrum({ freq: [10, 15, 20, 25], combined: [1, 1, 1, 1] }),
        b: makeSpectrum({ freq: [10, 20], combined: [0.008, 0.004] }),
      },
      (sensor) => `label ${sensor.id}`,
    );
    expect(prepared.freqAxis).toEqual([10, 15, 20, 25]);
    expect(prepared.entries.map(({ id, label }) => [id, label])).toEqual([
      ["a", "label a"],
      ["b", "label b"],
    ]);
    // Interpolated in amplitude between its bins, held beyond its last one.
    expect(prepared.entries[1].values).toEqual(
      [0.008, 0.006, 0.004, 0.004].map(amplitudeToDb),
    );
  });
});

describe("tweening", () => {
  const from = frame([10, 20], entry("a", [1, 2]), entry("b", [4, 5]));
  const to = frame([10, 20], entry("a", [3, 5]), entry("b", [7, 9]));

  test("moves every trace part of the way to the next frame", () => {
    expect(canTween(from, to)).toBe(true);
    expect(
      tweenFrame(from, to, 0.25).entries.map(({ values }) => values),
    ).toEqual([
      [1.5, 2.75],
      [4.75, 6],
    ]);
  });

  test("needs the same traces on the same axis", () => {
    const [a, b] = to.entries;
    expect(canTween(from, frame([10, 20], b, a))).toBe(false);
    expect(canTween(from, frame([10, 20], a))).toBe(false);
    expect(canTween(from, frame([10, 21], a, b))).toBe(false);
  });

  test("lasts at most 180 ms, 75% of a faster cadence, and not at all when too short to see", () => {
    expect(
      [Number.POSITIVE_INFINITY, 220, 165, 100, 50, 0].map(tweenDurationMs),
    ).toEqual([180, 180, 123.75, 75, 0, 0]);
  });
});

describe("chart scales", () => {
  test("a steady tone's peak reads the mg the report gives it: the three axes as a vector", () => {
    // A 30 mg tone on one axis: the combined spectrum (the RMS over the
    // three axes) holds 30 / sqrt(3) mg at its bin.
    expect(dbToMg(amplitudeToDb(0.03 / Math.sqrt(3)))).toBeCloseTo(30, 6);
    expect(amplitudeToDb(0)).toBe(0);
    expect(amplitudeToDb(1000)).toBe(100);
  });

  test.each([
    { values: [0, 10, 30], y: 40 },
    { values: [0, 4], y: 20 },
    { values: [0, 98], y: 100 },
  ])("leaves headroom above $values", ({ values, y }) => {
    expect(chartRanges(frame([10, 20, 30], entry("a", values)))).toEqual({
      x: { min: 10, max: 30 },
      y: { min: 0, max: y },
    });
  });

  test("frequency ticks land on round 1-2-5 steps", () => {
    expect(frequencyTicks({ min: 10, max: 30 }, 3)).toEqual([10, 20, 30]);
    expect(frequencyTicks({ min: 0, max: 200 }, 6)).toEqual([
      0, 50, 100, 150, 200,
    ]);
    expect(frequencyTicks({ min: 3.3, max: 187.5 }, 6)).toEqual([50, 100, 150]);
    expect(frequencyTicks({ min: 0, max: 1 }, 6)).toEqual([
      0, 0.2, 0.4, 0.6, 0.8, 1,
    ]);
  });

  test("amplitude ticks are round mg values on the dB scale", () => {
    const mg = (max: number) =>
      amplitudeTicks({ min: 0, max }, 7).map((tick) => tick.mg);
    // dB re 0.1 mg: 0 dB is 0.1 mg, every 20 dB is ten times more.
    expect(mg(30)).toEqual([0.1, 0.2, 0.5, 1, 2]);
    expect(mg(80)).toEqual([0.1, 1, 10, 100, 1000]);
    const [tenMg] = amplitudeTicks({ min: 39, max: 41 }, 7);
    expect(tenMg.mg).toBe(10);
    expect(tenMg.db).toBeCloseTo(40, 9);
  });

  test("finds the bin nearest a frequency", () => {
    expect(closestIndex([10, 20, 30], 19)).toBe(1);
    expect(closestIndex([10, 20, 30], 99)).toBe(2);
    expect(closestIndex([], 10)).toBeNull();
  });
});
