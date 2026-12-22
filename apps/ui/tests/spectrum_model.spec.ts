import { describe, expect, test, vi } from "vitest";

import type { SeriesEntry } from "../src/pages/spectrum/spectrum_frame";
import {
  bandStatus,
  bandsAt,
  focusMarker,
  inspect,
  legendItem,
  orderBands,
  overlayMessage,
} from "../src/pages/spectrum/spectrum_model";
import { echoT as t } from "./echo_i18n";

vi.mock("../src/i18n", async (original) =>
  (await import("./echo_i18n")).withEchoT(await original()),
);

// A sensor's strength (dB above its floor) is not its peak bin's chart level;
// it ranks by mg, as the report ranks locations, not by dB.
const front: SeriesEntry = {
  id: "a",
  label: "Front",
  color: "red",
  values: [5, 12, 3, 1],
  strengthDb: 6,
  peakMg: 120,
  peakHz: 19,
};
const rear: SeriesEntry = {
  id: "b",
  label: "Rear",
  color: "blue",
  values: [2, 4, 8, 6],
  strengthDb: 9,
  peakMg: 80,
  peakHz: 31,
};
const frame = { freqAxis: [10, 20, 30, 40], entries: [front, rear] };
const nobody = () => null;
const bands = orderBands(
  {
    basis_speed_source: null,
    wheel: { rpm: 600, mode: null, reason: null },
    driveshaft: { rpm: null, mode: null, reason: null },
    engine: { rpm: null, mode: null, reason: null },
    order_bands: [
      { key: "wheel_1x", code: "T1", center_hz: 20, tolerance: 0.1 },
      { key: "engine_1x", code: "E1", center_hz: 30, tolerance: 0.1 },
      { key: "broken", code: "X", center_hz: 0, tolerance: 0.1 },
    ],
  },
  null,
  nobody,
);

// Every band leads with the report's workshop label (T1, P1, E2).
const coded = (code: string, band: string) =>
  t("bands.with_code", { code, band });
const wheelLabel = coded("T1", "bands.wheel_1x");
const engineLabel = coded(
  "E1",
  t("bands.with_basis", {
    band: "bands.engine_1x",
    basis: "bands.basis.estimated_top_gear",
  }),
);

describe("order bands", () => {
  test("turns valid server bands into labelled frequency ranges", () => {
    expect(bands.map((band) => [band.label, band.min_hz, band.max_hz])).toEqual(
      [
        [wheelLabel, 18, 22],
        [engineLabel, 27, 33],
      ],
    );
    expect(orderBands(null, null, nobody)).toEqual([]);
  });

  test("engine bands say whether the RPM is measured or assumes top gear", () => {
    const measured = orderBands(
      {
        basis_speed_source: null,
        wheel: { rpm: 600, mode: null, reason: null },
        driveshaft: { rpm: 1800, mode: null, reason: null },
        engine: { rpm: 2400, mode: "measured", reason: null },
        order_bands: [
          {
            key: "driveshaft_engine_1x",
            code: "P1/E1",
            center_hz: 40,
            tolerance: 0.1,
          },
          { key: "driveshaft_1x", code: "P1", center_hz: 30, tolerance: 0.1 },
        ],
      },
      "PHEV",
      nobody,
    );
    expect(measured.map((band) => band.label)).toEqual([
      coded(
        "P1/E1",
        t("bands.with_basis", {
          band: "bands.driveshaft_engine_1x",
          basis: "bands.basis.measured",
        }),
      ),
      coded("P1", "bands.driveshaft_1x"),
    ]);
  });

  test("an EV's driveline band is its motor and it has no engine bands", () => {
    const ev = orderBands(
      {
        basis_speed_source: null,
        wheel: { rpm: 600, mode: null, reason: null },
        driveshaft: { rpm: 5400, mode: null, reason: null },
        engine: { rpm: 5400, mode: "calculated", reason: null },
        order_bands: [
          { key: "wheel_1x", code: "T1", center_hz: 10, tolerance: 0.1 },
          {
            key: "driveshaft_engine_1x",
            code: "P1/E1",
            center_hz: 90,
            tolerance: 0.1,
          },
          { key: "engine_2x", code: "E2", center_hz: 180, tolerance: 0.1 },
        ],
      },
      "EV",
      nobody,
    );
    expect(ev.map((band) => band.label)).toEqual([
      coded("T1", "bands.wheel_1x"),
      coded("P1/E1", "bands.motor_1x"),
    ]);
  });

  test("a band the live spectra hear names its sensors, strongest first", () => {
    const names: Record<string, string> = { a: "Front Left", b: "Rear Right" };
    const heard = orderBands(
      {
        basis_speed_source: null,
        wheel: { rpm: 600, mode: null, reason: null },
        driveshaft: { rpm: null, mode: null, reason: null },
        engine: { rpm: null, mode: null, reason: null },
        order_bands: [
          {
            key: "wheel_1x",
            code: "T1",
            center_hz: 20,
            tolerance: 0.1,
            // A sensor the page does not know is left out.
            heard_at: ["b", "gone", "a"],
          },
          { key: "wheel_2x", code: "T2", center_hz: 40, tolerance: 0.1 },
        ],
      },
      null,
      (id) => names[id] ?? null,
    );
    expect(heard.map((band) => [band.label, band.heardAt])).toEqual([
      [
        t("bands.heard_at", {
          band: coded("T1", "bands.wheel_1x"),
          sensors: "Rear Right, Front Left",
        }),
        "Rear Right, Front Left",
      ],
      [coded("T2", "bands.wheel_2x"), null],
    ]);
  });

  test("an engine's own orders are engine bands and its firing order says so", () => {
    const six = orderBands(
      {
        basis_speed_source: null,
        wheel: { rpm: 600, mode: null, reason: null },
        driveshaft: { rpm: 1800, mode: null, reason: null },
        engine: { rpm: 2400, mode: "measured", reason: null },
        order_bands: [
          { key: "engine_1x", code: "E1", center_hz: 40, tolerance: 0.1 },
          {
            key: "engine_3x",
            code: "E3",
            center_hz: 120,
            tolerance: 0.1,
            firing: true,
          },
          { key: "engine_1_5x", code: "E1.5", center_hz: 60, tolerance: 0.1 },
        ],
      },
      "ICE",
      nobody,
    );
    const basis = "bands.basis.measured";
    expect(six.map((band) => band.label)).toEqual([
      coded("E1", t("bands.with_basis", { band: "bands.engine_1x", basis })),
      coded(
        "E3",
        t("bands.with_basis", {
          band: t("bands.firing", {
            band: t("bands.engine_order", { order: "3x" }),
          }),
          basis,
        }),
      ),
      coded(
        "E1.5",
        t("bands.with_basis", {
          band: t("bands.engine_order", { order: "1.5x" }),
          basis,
        }),
      ),
    ]);
  });

  test("lists the bands at a frequency", () => {
    expect(bandsAt(bands, 20).map((band) => band.label)).toEqual([wheelLabel]);
    expect(bandsAt(bands, 40)).toEqual([]);
  });
});

describe("band status", () => {
  const blank = { rpm: null, mode: null, reason: null };
  const speeds = (
    overrides: Partial<NonNullable<Parameters<typeof orderBands>[0]>>,
  ) => ({
    basis_speed_source: null,
    wheel: blank,
    driveshaft: blank,
    engine: blank,
    order_bands: [],
    ...overrides,
  });
  const states = (status: ReturnType<typeof bandStatus>) =>
    status.families.map((family) => [family.key, family.state, family.note]);

  test("without a car the spectrum says bands need one", () => {
    expect(
      bandStatus({
        carActive: false,
        fuelType: null,
        speeds: null,
        speedMps: 20,
        gpsReceiverMissing: false,
      }),
    ).toEqual({ message: "spectrum.bands.need_car", families: [] });
  });

  test("names the reference each blank family needs and the engine basis", () => {
    const status = bandStatus({
      carActive: true,
      fuelType: null,
      speeds: speeds({
        wheel: { rpm: 600, mode: null, reason: null },
        driveshaft: { rpm: null, mode: null, reason: "missing_final_drive" },
        engine: { rpm: 2000, mode: "calculated", reason: null },
      }),
      speedMps: 20,
      gpsReceiverMissing: false,
    });
    expect(status.message).toBeNull();
    expect(states(status)).toEqual([
      ["wheel", "on", null],
      [
        "driveline",
        "missing",
        "spectrum.bands.needs.driveline.missing_final_drive",
      ],
      ["engine", "on", "bands.basis.estimated_top_gear"],
    ]);
  });

  test("an EV lists its motor and no engine family", () => {
    const status = bandStatus({
      carActive: true,
      fuelType: "EV",
      speeds: speeds({
        wheel: { rpm: 600, mode: null, reason: null },
        driveshaft: { rpm: 5400, mode: null, reason: null },
        engine: { rpm: null, mode: null, reason: "missing_gear_ratio" },
      }),
      speedMps: 20,
      gpsReceiverMissing: false,
    });
    expect(status.families.map((family) => [family.key, family.label])).toEqual(
      [
        ["wheel", "spectrum.bands.family.wheel"],
        ["driveline", "spectrum.bands.family.motor"],
      ],
    );
  });

  test("without speed it says why: parked, no speed, or no GPS receiver", () => {
    const waiting = speeds({
      wheel: { rpm: null, mode: null, reason: "speed_unavailable" },
    });
    const message = (speedMps: number | null, gpsReceiverMissing: boolean) =>
      bandStatus({
        carActive: true,
        fuelType: null,
        speeds: waiting,
        speedMps,
        gpsReceiverMissing,
      }).message;
    expect(message(0, false)).toBe("spectrum.bands.need_motion");
    expect(message(null, false)).toBe("spectrum.bands.need_speed");
    expect(message(null, true)).toBe(
      "spectrum.bands.need_speed speed.gps_no_receiver.title: speed.gps_no_receiver.body",
    );
    expect(
      states(
        bandStatus({
          carActive: true,
          fuelType: null,
          speeds: null,
          speedMps: null,
          gpsReceiverMissing: false,
        }),
      ).map(([, state]) => state),
    ).toEqual(["waiting", "waiting", "waiting"]);
  });
});

describe("trace focus", () => {
  test("marks the pinned trace's peak, else the strongest one's in mg (not the most dB above its floor)", () => {
    const strongest = { color: "red", freq: 20, value: 12 };
    expect(focusMarker(frame, null)).toEqual(strongest);
    expect(focusMarker(frame, "b")).toEqual({
      color: "blue",
      freq: 30,
      value: 8,
    });
    expect(focusMarker(frame, "gone")).toEqual(strongest);
    expect(
      focusMarker({ ...frame, entries: [{ ...front, peakHz: null }] }, null),
    ).toBeNull();
    expect(focusMarker({ freqAxis: [], entries: [] }, null)).toBeNull();
  });

  test("legend chips show each level and which trace is isolated", () => {
    expect(legendItem(front, null)).toEqual({
      level: 'spectrum.legend.sensor_level:{"value":"6"}',
      title: 'spectrum.legend.focus_series:{"sensor":"Front"}',
      ariaLabel:
        'Front. spectrum.legend.state_visible. spectrum.legend.sensor_level:{"value":"6"}',
      state: undefined,
    });
    expect(legendItem(front, "a")).toMatchObject({
      title: "spectrum.legend.clear_focus",
      state: "active",
    });
    expect(legendItem(rear, "a")).toMatchObject({
      ariaLabel:
        'Rear. spectrum.legend.state_inactive. spectrum.legend.sensor_level:{"value":"9"}',
      state: "muted",
    });
  });
});

describe("inspector", () => {
  test("describes the hovered bin in mg, else the focused sensor's strength above floor, else a hint", () => {
    const hovered = inspect(frame, bands, null, 2);
    expect(hovered.text).toBe(
      `${t("spectrum.inspector_hover", { freq: "30.0", sensor: "Front", value: "0.14" })} · ${engineLabel}`,
    );
    // The band legend lists the bands at the inspected frequency.
    expect(hovered.bands.map((band) => band.label)).toEqual([engineLabel]);
    // A frequency outside every order band gets no band suffix at all.
    expect(inspect(frame, bands, null, 3)).toEqual({
      text: t("spectrum.inspector_hover", {
        freq: "40.0",
        sensor: "Front",
        value: "0.11",
      }),
      bands: [],
    });
    expect(inspect(frame, bands, null, null).text).toBe(
      `${t("spectrum.inspector_focus_strongest", { freq: "20.0", sensor: "Front", mg: "120", value: "6" })} · ${wheelLabel}`,
    );
    expect(inspect(frame, bands, "b", null).text).toBe(
      `${t("spectrum.inspector_focus_selected", { freq: "30.0", sensor: "Rear", mg: "80", value: "9" })} · ${engineLabel}`,
    );
    expect(inspect({ freqAxis: [], entries: [] }, bands, null, null)).toEqual({
      text: "spectrum.inspector_idle",
      bands: [],
    });
  });
});

describe("overlay", () => {
  const message = (overrides: Partial<Parameters<typeof overlayMessage>[0]>) =>
    overlayMessage({
      payloadError: null,
      hasReceivedPayload: true,
      wsState: "connected",
      hasData: true,
      ...overrides,
    });

  test("hides while live data is drawn", () => {
    expect(message({})).toBeNull();
  });

  test("explains the most important problem first", () => {
    // The validator's detail (English, technical) stays in the log.
    expect(
      message({
        payloadError: { kind: "invalid_payload", detail: "bad" },
        wsState: "stale",
      }),
    ).toBe("ws.payload_error");
    // A payload the server failed to build is its fault, not a bad payload.
    expect(
      message({
        payloadError: { kind: "server_build_failed", detail: "bad" },
        wsState: "stale",
      }),
    ).toBe("ws.payload_build_failed");
    expect(message({ wsState: "connecting", hasReceivedPayload: false })).toBe(
      "spectrum.loading",
    );
    expect(message({ wsState: "reconnecting" })).toBe("ws.connecting");
    expect(message({ wsState: "stale" })).toBe("spectrum.stale");
    expect(message({ hasData: false })).toBe("spectrum.empty");
  });
});
