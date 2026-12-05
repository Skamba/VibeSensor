/**
 * Tests for WS payload contract (schema_version) and shared-freq optimization.
 *
 * Validates:
 *  1. adaptServerPayload uses shared top-level freq when per-sensor freq is absent
 *  2. adaptServerPayload prefers per-sensor freq when present (mismatch case)
 *  3. adaptServerPayload warns once on an unknown schema version
 *
 * A missing schema_version is rejected by validateLiveWsPayload; see
 * ws_payload_validator.spec.ts.
 */

import { afterEach, describe, expect, test, vi } from "vitest";
import {
  EXPECTED_SCHEMA_VERSION,
  type StrengthMetricsPayload,
  type WsSensorInfo,
} from "../src/contracts/ws_payload_types";
import type { components as HttpComponents } from "../src/generated/http_api_contracts";
import {
  adaptServerPayload,
  ServerPayloadBuildError,
} from "../src/server_payload";

// Compile-time guard: if `frame_samples` ever regresses to optional in either
// generated contract, this file fails `tsc` before runtime tests run. Keeps
// #3000 closed for good — matches schema `required` list.
type RequiredKeys<T> = {
  [K in keyof T]-?: object extends Pick<T, K> ? never : K;
}[keyof T];

type _WsFrameSamplesRequired =
  "frame_samples" extends RequiredKeys<WsSensorInfo> ? true : never;
type _HttpFrameSamplesRequired =
  "frame_samples" extends RequiredKeys<
    HttpComponents["schemas"]["SensorApiRow"]
  >
    ? true
    : never;
const _wsFrameSamplesRequired: _WsFrameSamplesRequired = true;
const _httpFrameSamplesRequired: _HttpFrameSamplesRequired = true;
void _wsFrameSamplesRequired;
void _httpFrameSamplesRequired;

afterEach(() => {
  vi.restoreAllMocks();
});

function makeStrengthMetrics(
  overrides: Partial<StrengthMetricsPayload> = {},
): StrengthMetricsPayload {
  return {
    vibration_strength_db: 0,
    peak_amp_g: 0,
    noise_floor_amp_g: 0,
    strength_bucket: null,
    top_peaks: [],
    ...overrides,
  };
}

const basePayload = {
  schema_version: EXPECTED_SCHEMA_VERSION,
  server_time: "2026-01-01T00:00:00Z",
  sensors: [],
  selected_sensor_id: null,
  rotational_speeds: null,
  speed_mps: 10,
};

async function loadFreshServerPayloadModule(): Promise<{
  adaptServerPayload: typeof import("../src/server_payload").adaptServerPayload;
  uiLogger: typeof import("../src/ui_logger").uiLogger;
}> {
  vi.resetModules();
  const { uiLogger } = await import("../src/ui_logger");
  const { adaptServerPayload } = await import("../src/server_payload");
  return { adaptServerPayload, uiLogger };
}

function requireSpectra(adapted: ReturnType<typeof adaptServerPayload>) {
  expect(adapted.spectra).not.toBeNull();
  if (!adapted.spectra) throw new Error("Expected adapted spectra");
  return adapted.spectra;
}

// ---------------------------------------------------------------------------
// Schema version handling
// ---------------------------------------------------------------------------
describe("schema_version handling", () => {
  test("accepts matching schema_version without error", async () => {
    const { adaptServerPayload, uiLogger } =
      await loadFreshServerPayloadModule();
    const errorSpy = vi
      .spyOn(uiLogger, "error")
      .mockImplementation(() => undefined);

    const adapted = adaptServerPayload({ ...basePayload });

    expect(adapted.speed_mps).toBe(10);
    expect(errorSpy).not.toHaveBeenCalled();
  });

  test("accepts an unknown schema_version and logs it once across repeated mismatches", async () => {
    const { adaptServerPayload, uiLogger } =
      await loadFreshServerPayloadModule();
    const errorSpy = vi
      .spyOn(uiLogger, "error")
      .mockImplementation(() => undefined);

    const first = adaptServerPayload({
      ...basePayload,
      schema_version: "999",
    });
    expect(first.speed_mps).toBe(10);
    expect(errorSpy).toHaveBeenCalledTimes(1);
    adaptServerPayload({
      ...basePayload,
      schema_version: "999",
      server_time: "2026-01-01T00:00:01Z",
    });

    expect(errorSpy).toHaveBeenCalledTimes(1);
  });
});

// ---------------------------------------------------------------------------
// Shared freq optimization (Part A1)
// ---------------------------------------------------------------------------
describe("shared freq optimization", () => {
  test("returns null spectra when the payload omits spectra", () => {
    const adapted = adaptServerPayload({ ...basePayload });

    expect(adapted.spectra).toBeNull();
  });

  test("uses shared top-level freq when per-sensor freq is absent", () => {
    const adapted = adaptServerPayload({
      ...basePayload,
      spectra: {
        frame_fingerprint: "sensor1:0:0:1|sensor2:1:0:2",
        freq: [10, 20, 30],
        sensors: {
          sensor1: {
            combined_spectrum_amp_g: [0.01, 0.02, 0.03],
            peak_mg: 100,
            strength_metrics: makeStrengthMetrics({
              vibration_strength_db: 12,
            }),
          },
          sensor2: {
            combined_spectrum_amp_g: [0.04, 0.05, 0.06],
            peak_mg: 100,
            strength_metrics: makeStrengthMetrics({ vibration_strength_db: 8 }),
          },
        },
      },
    });
    const spectra = requireSpectra(adapted);
    expect(spectra.frame_fingerprint).toBe("sensor1:0:0:1|sensor2:1:0:2");
    expect(spectra.sensors.sensor1.freq).toEqual([10, 20, 30]);
    expect(spectra.sensors.sensor2.freq).toEqual([10, 20, 30]);
    expect(spectra.sensors.sensor1.strength_metrics.peak_amp_g).toBe(0);
    expect(spectra.sensors.sensor1.strength_metrics.noise_floor_amp_g).toBe(0);
    expect(spectra.sensors.sensor1.strength_metrics.top_peaks).toEqual([]);
  });

  test("still works with old-style per-sensor freq (no shared)", () => {
    const adapted = adaptServerPayload({
      ...basePayload,
      spectra: {
        freq: [],
        sensors: {
          sensor1: {
            freq: [10, 20, 30],
            combined_spectrum_amp_g: [0.01, 0.02, 0.03],
            peak_mg: 100,
            strength_metrics: makeStrengthMetrics({
              vibration_strength_db: 12,
            }),
          },
        },
      },
    });
    const spectra = requireSpectra(adapted);
    expect(spectra.sensors.sensor1.freq).toEqual([10, 20, 30]);
  });

  test.each([
    {
      name: "neither shared nor per-sensor freq is available",
      sharedFreq: [],
      sensorFreq: undefined,
    },
    {
      name: "freq and amplitude bin counts differ",
      sharedFreq: undefined,
      sensorFreq: [10, 20],
    },
  ])("skips a sensor when $name", ({ sharedFreq, sensorFreq }) => {
    const adapted = adaptServerPayload({
      ...basePayload,
      spectra: {
        ...(sharedFreq ? { freq: sharedFreq } : {}),
        sensors: {
          sensor1: {
            ...(sensorFreq ? { freq: sensorFreq } : {}),
            combined_spectrum_amp_g: [0.01, 0.02, 0.03],
            peak_mg: 100,
            strength_metrics: makeStrengthMetrics({
              vibration_strength_db: 12,
            }),
          },
        },
      },
    });
    expect(requireSpectra(adapted).sensors).toEqual({});
  });

  test("skips sensor when strength metrics are missing", () => {
    const adapted = adaptServerPayload({
      ...basePayload,
      spectra: {
        sensors: {
          bad: { freq: [10], combined_spectrum_amp_g: [0.01] },
          good: {
            freq: [10, 20],
            combined_spectrum_amp_g: [0.01, 0.02],
            peak_mg: 100,
            strength_metrics: makeStrengthMetrics({ vibration_strength_db: 5 }),
          },
        },
      },
    });

    const spectra = requireSpectra(adapted);
    expect(spectra.sensors).not.toHaveProperty("bad");
    expect(spectra.sensors).toHaveProperty("good");
  });

  test("handles mixed: some sensors with per-sensor freq, some without", () => {
    const adapted = adaptServerPayload({
      ...basePayload,
      spectra: {
        freq: [10, 20, 30],
        sensors: {
          sensor1: {
            combined_spectrum_amp_g: [0.01, 0.02, 0.03],
            peak_mg: 100,
            strength_metrics: makeStrengthMetrics({
              vibration_strength_db: 12,
            }),
          },
          sensor2: {
            freq: [15, 25, 35],
            combined_spectrum_amp_g: [0.04, 0.05, 0.06],
            peak_mg: 100,
            strength_metrics: makeStrengthMetrics({ vibration_strength_db: 8 }),
          },
        },
      },
    });
    const spectra = requireSpectra(adapted);
    // sensor1 uses shared freq
    expect(spectra.sensors.sensor1.freq).toEqual([10, 20, 30]);
    // sensor2 uses its own per-sensor freq
    expect(spectra.sensors.sensor2.freq).toEqual([15, 25, 35]);
  });

  test("reuses validated sensor and rotational speed references in hot path", () => {
    const sensor = {
      id: "sensor1",
      name: "Front Left",
      connected: true,
      mac_address: "001122334455",
      location_code: "front_left_wheel",
      last_seen_age_ms: 5,
      dropped_frames: 0,
      frame_loss_recent: false,
      frames_total: 100,
      frame_samples: 512,
      sample_rate_hz: 1600,
      firmware_version: "fw-1.0.0",
      firmware_status: "current",
    };
    const rotationalSpeeds = {
      basis_speed_source: "gps",
      wheel: { rpm: 738, mode: "calculated", reason: null },
      driveshaft: { rpm: 1476, mode: "calculated", reason: null },
      engine: { rpm: 2208, mode: "calculated", reason: null },
      order_bands: [
        { key: "wheel_1x", code: "T1", center_hz: 12.3, tolerance: 0.08 },
      ],
    };

    const adapted = adaptServerPayload({
      ...basePayload,
      sensors: [sensor],
      rotational_speeds: rotationalSpeeds,
    });

    expect(adapted.sensors).toHaveLength(1);
    expect(adapted.sensors[0]).toBe(sensor);
    expect(adapted.rotational_speeds).toBe(rotationalSpeeds);
  });

  test("reuses shared frequency and strength metric references for accepted spectra", () => {
    const sharedFreq = [10, 20, 30];
    const strengthMetrics = makeStrengthMetrics({ vibration_strength_db: 12 });

    const adapted = adaptServerPayload({
      ...basePayload,
      spectra: {
        freq: sharedFreq,
        sensors: {
          sensor1: {
            combined_spectrum_amp_g: [0.01, 0.02, 0.03],
            peak_mg: 100,
            strength_metrics: strengthMetrics,
          },
        },
      },
    });
    const spectra = requireSpectra(adapted);

    expect(spectra.sensors.sensor1.freq).toBe(sharedFreq);
    expect(spectra.sensors.sensor1.strength_metrics).toBe(strengthMetrics);
  });
});

// ---------------------------------------------------------------------------
// Server error frame
// ---------------------------------------------------------------------------
describe("server error frame", () => {
  test("the server's build-failure frame is reported as such, not as invalid", () => {
    const thrown = (() => {
      try {
        adaptServerPayload({ error: "payload_build_failed" });
      } catch (error) {
        return error;
      }
      return null;
    })();

    expect(thrown).toBeInstanceOf(ServerPayloadBuildError);
    expect((thrown as ServerPayloadBuildError).code).toBe(
      "payload_build_failed",
    );
  });

  test("an unknown error code is still rejected as an invalid payload", () => {
    expect(() => adaptServerPayload({ error: "something_else" })).toThrow(
      expect.not.objectContaining({ name: "ServerPayloadBuildError" }),
    );
  });
});
