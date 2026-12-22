import { afterEach, describe, expect, test, vi } from "vitest";

import { defaultLiveAnalysisConfig } from "../src/constants";
import type { LiveWsPayload } from "../src/contracts/ws_payload_types";
import { demoPayload } from "../src/demo";
import { parseLivePayload } from "../src/live_payload";
import { makeLivePayload, makeSensor, makeSpectrum } from "./live_fixtures";

afterEach(() => {
  vi.restoreAllMocks();
});

const metrics = makeSpectrum().strength_metrics;
const series = { combined_spectrum_amp_g: [1, 2, 3], peak_mg: 100 };
const complete = { ...series, strength_metrics: metrics };
const wheel = { rpm: 10, mode: "calculated", reason: null } as const;
const speeds: NonNullable<LiveWsPayload["rotational_speeds"]> = {
  basis_speed_source: "gps",
  wheel,
  driveshaft: wheel,
  engine: wheel,
  order_bands: [{ key: "1x", code: "T1", center_hz: 40, tolerance: 0.5 }],
};

const spectraOf = (spectra: LiveWsPayload["spectra"]) =>
  parseLivePayload(makeLivePayload({ ...(spectra ? { spectra } : {}) }))
    .spectra;

describe("contract check", () => {
  test("passes valid sensors and speeds on as they are", () => {
    const sensors = [makeSensor("s1")];
    const live = parseLivePayload(
      makeLivePayload({ sensors, rotational_speeds: speeds, speed_mps: 10 }),
    );
    expect(live.sensors).toBe(sensors);
    expect(live.rotational_speeds).toBe(speeds);
    expect(live.speed_mps).toBe(10);
  });

  test.each([
    ["schema_version", { schema_version: undefined }],
    [
      "sensors/0/frames_total",
      { sensors: [{ ...makeSensor("s"), frames_total: "10" }] },
    ],
    [
      "sensors/0/frame_samples",
      { sensors: [{ ...makeSensor("s"), frame_samples: undefined }] },
    ],
    [
      "rotational_speeds/wheel/rpm",
      { rotational_speeds: { ...speeds, wheel: { ...wheel, rpm: undefined } } },
    ],
    [
      "rotational_speeds/order_bands/0/tolerance",
      {
        rotational_speeds: {
          ...speeds,
          order_bands: [
            { key: "1x", code: "T1", center_hz: 40, tolerance: "wide" },
          ],
        },
      },
    ],
    ["spectra/freq", { spectra: { freq: [10, "bad", 30] } }],
    ["spectra/frame_fingerprint", { spectra: { frame_fingerprint: 123 } }],
    [
      "spectra/sensors/s/strength_metrics/top_peaks/0/amp",
      {
        spectra: {
          sensors: {
            s: {
              ...series,
              strength_metrics: {
                ...metrics,
                top_peaks: [{ ...metrics.top_peaks[0], amp: "bad" }],
              },
            },
          },
        },
      },
    ],
  ])("names the field a malformed payload fails on: %s", (path, patch) => {
    expect(() => parseLivePayload({ ...makeLivePayload(), ...patch })).toThrow(
      `Invalid websocket payload: /${path} `,
    );
  });

  test("logs an unknown schema version once and still reads the payload", () => {
    const error = vi
      .spyOn(console, "error")
      .mockImplementation(() => undefined);
    const unknown = makeLivePayload({ schema_version: "999", speed_mps: 10 });
    expect(parseLivePayload(unknown).speed_mps).toBe(10);
    parseLivePayload(unknown);
    expect(error).toHaveBeenCalledTimes(1);
  });
});

describe("spectra", () => {
  test("a payload without spectra has none", () => {
    expect(spectraOf(undefined)).toBeNull();
  });

  test("each sensor reads its own frequency axis, else the shared one", () => {
    const spectra = spectraOf({
      frame_fingerprint: "f1",
      freq: [10, 20, 30],
      sensors: { shared: complete, own: { ...complete, freq: [15, 25, 35] } },
    });
    expect(spectra?.fingerprint).toBe("f1");
    expect(spectra?.sensors.shared).toEqual({
      freq: [10, 20, 30],
      combined: [1, 2, 3],
      peak_mg: 100,
      strength_metrics: metrics,
    });
    expect(spectra?.sensors.own.freq).toEqual([15, 25, 35]);
  });

  test.each([
    ["no frequency axis", complete],
    ["a frequency axis of another length", { ...complete, freq: [10, 20] }],
    ["no strength metrics", { ...series, freq: [10, 20, 30] }],
  ])("skips a sensor with %s", (_name, bad) => {
    const good = { ...complete, freq: [10, 20, 30] };
    expect(
      Object.keys(spectraOf({ sensors: { bad, good } })?.sensors ?? {}),
    ).toEqual(["good"]);
  });
});

test("the demo payload is a valid live payload with five sensors", () => {
  const live = parseLivePayload(demoPayload());
  expect(live.sensors.map((sensor) => sensor.sample_rate_hz)).toEqual(
    Array(5).fill(defaultLiveAnalysisConfig.sampleRateHz),
  );
  expect(Object.keys(live.spectra?.sensors ?? {})).toContain("aabbcc001122");
  expect(live.rotational_speeds?.order_bands).toHaveLength(4);
});
