import type { FuelType } from "../../capabilities";
import type { WsRotationalSpeeds } from "../../contracts/ws_payload_types";
import { fmt, formatMg } from "../../format";
import { t } from "../../i18n";
import type { LivePayloadProblem } from "../../live_store";
import { heardAtText } from "../../sensor_locations";
import type { WsUiState } from "../../ws";
import { closestIndex, dbToMg } from "./scale";
import type { SeriesEntry, SpectrumFrame } from "./spectrum_frame";

/** Pure models for the live spectrum: bands, legend, inspector, overlay. */

export interface ChartBand {
  label: string;
  min_hz: number;
  max_hz: number;
  color: string;
  /** Where the last few seconds' spectra hear the order, named, strongest first. */
  heardAt: string | null;
}

export interface FocusMarker {
  color: string;
  freq: number;
  /** The trace's chart value at `freq`. */
  value: number;
}

export const formatHz = (value: number) => fmt(value, value >= 100 ? 0 : 1);

const BAND_COLORS: Record<string, string> = {
  wheel_1x: "rgba(15,157,88,0.16)",
  wheel_2x: "rgba(15,157,88,0.12)",
  driveshaft_1x: "rgba(11,87,208,0.14)",
  engine_1x: "rgba(197,34,31,0.14)",
  engine_2x: "rgba(197,34,31,0.11)",
  driveshaft_engine_1x: "rgba(112,86,166,0.16)",
};

/** An engine order's band: `engine_3x` is E3, `engine_1_5x` E1.5. */
const ENGINE_ORDER_KEY = /^engine_(\d+)(?:_(\d))?x$/;

/**
 * An EV's motor turns at the driveline order (wheel speed × reduction ratio),
 * so its driveline band is the motor's and it has no engine bands.
 */
const EV_MOTOR_KEYS = ["driveshaft_1x", "driveshaft_engine_1x"];

function bandName(key: string, electric: boolean): string {
  if (electric && EV_MOTOR_KEYS.includes(key)) {
    return t("bands.motor_1x");
  }
  const engineOrder = BAND_COLORS[key] ? null : ENGINE_ORDER_KEY.exec(key);
  if (!engineOrder) {
    return t(`bands.${key}`);
  }
  const order = Number(engineOrder[1]) + Number(engineOrder[2] ?? 0) / 10;
  return t("bands.engine_order", {
    order: `${fmt(order, Number.isInteger(order) ? 0 : 1)}x`,
  });
}

/** "measured" with fresh OBD-II RPM, else "est., top gear" (estimated from speed). */
function engineBasis(speeds: WsRotationalSpeeds): string {
  return t(
    speeds.engine.mode === "measured"
      ? "bands.basis.measured"
      : "bands.basis.estimated_top_gear",
  );
}

/**
 * Order reference bands from the server's rotational speeds, each labelled
 * with the sensors that hear its order (`sensorName` names a sensor id).
 */
export function orderBands(
  speeds: WsRotationalSpeeds | null,
  fuelType: FuelType,
  sensorName: (sensorId: string) => string | null,
): ChartBand[] {
  const electric = fuelType === "EV";
  return (speeds?.order_bands ?? []).flatMap((band) => {
    const { key, center_hz: center, tolerance } = band;
    const engine = key === "driveshaft_engine_1x" || ENGINE_ORDER_KEY.test(key);
    if (center <= 0 || (electric && engine && !EV_MOTOR_KEYS.includes(key))) {
      return [];
    }
    let label = bandName(key, electric);
    if (band.firing) {
      label = t("bands.firing", { band: label });
    }
    if (speeds && engine && !electric) {
      label = t("bands.with_basis", {
        band: label,
        basis: engineBasis(speeds),
      });
    }
    // The report's workshop label (T1, P1, E2) leads, so both name an order
    // alike; where the order is heard, at which sensors follows.
    label = t("bands.with_code", { code: band.code, band: label });
    const heardAt = heardAtText(band.heard_at, sensorName);
    if (heardAt) {
      label = t("bands.heard_at", { band: label, sensors: heardAt });
    }
    return {
      label,
      min_hz: Math.max(0, center * (1 - tolerance)),
      max_hz: center * (1 + tolerance),
      color: BAND_COLORS[key] ?? BAND_COLORS["engine_2x"],
      heardAt,
    };
  });
}

type BandFamilyKey = "wheel" | "driveline" | "engine";

interface BandFamily {
  key: BandFamilyKey;
  label: string;
  /** `on`: drawn; `missing`: a car reference is missing; `waiting`: no speed yet. */
  state: "on" | "missing" | "waiting";
  /** How the engine RPM is known, or what the family needs. */
  note: string | null;
}

export interface BandStatus {
  /** Why no bands are drawn at all, when that is the case. */
  message: string | null;
  families: BandFamily[];
}

/**
 * Which order families the live spectrum can draw, and what each one needs.
 * The spectrum itself always shows; only the bands need a car and a speed.
 * An EV has no engine family and its driveline family is its motor.
 */
export function bandStatus(input: {
  /** `false` once the cars have loaded and none is active. */
  carActive: boolean;
  fuelType: FuelType;
  speeds: WsRotationalSpeeds | null;
  speedMps: number | null;
  gpsReceiverMissing: boolean;
}): BandStatus {
  if (!input.carActive) {
    return { message: t("spectrum.bands.need_car"), families: [] };
  }
  const { speeds } = input;
  const electric = input.fuelType === "EV";
  const family = (
    key: BandFamilyKey,
    value: WsRotationalSpeeds["wheel"] | undefined,
  ): BandFamily => {
    const label = t(
      electric && key === "driveline"
        ? "spectrum.bands.family.motor"
        : `spectrum.bands.family.${key}`,
    );
    if (speeds && value && value.rpm !== null) {
      const note = key === "engine" ? engineBasis(speeds) : null;
      return { key, label, state: "on", note };
    }
    // Every other reason names a missing reference.
    const reason = value?.reason ?? "speed_unavailable";
    return reason === "speed_unavailable"
      ? { key, label, state: "waiting", note: null }
      : {
          key,
          label,
          state: "missing",
          note: t(`spectrum.bands.needs.${key}.${reason}`),
        };
  };
  const families = [
    family("wheel", speeds?.wheel),
    family("driveline", speeds?.driveshaft),
    ...(electric ? [] : [family("engine", speeds?.engine)]),
  ];
  if (!families.some(({ state }) => state === "waiting")) {
    return { message: null, families };
  }
  const message =
    input.speedMps === 0
      ? t("spectrum.bands.need_motion")
      : input.gpsReceiverMissing
        ? `${t("spectrum.bands.need_speed")} ${t("speed.gps_no_receiver.title")}: ${t("speed.gps_no_receiver.body")}`
        : t("spectrum.bands.need_speed");
  return { message, families };
}

export function bandsAt(
  bands: readonly ChartBand[],
  freqHz: number,
): ChartBand[] {
  return bands.filter((band) => freqHz >= band.min_hz && freqHz <= band.max_hz);
}

/** The pinned trace, else the strongest one (the report's ranking: by mg). */
function focusEntry(
  entries: readonly SeriesEntry[],
  pinnedId: string | null,
): SeriesEntry | null {
  const strongest = () =>
    entries.reduce<SeriesEntry | null>(
      (best, entry) => (best && best.peakMg >= entry.peakMg ? best : entry),
      null,
    );
  return entries.find((entry) => entry.id === pinnedId) ?? strongest();
}

/** The focused trace at its reported strongest peak, snapped to the grid. */
export function focusMarker(
  { entries, freqAxis }: SpectrumFrame,
  pinnedId: string | null,
): FocusMarker | null {
  const entry = focusEntry(entries, pinnedId);
  if (!entry || entry.peakHz === null) {
    return null;
  }
  const index = closestIndex(freqAxis, entry.peakHz);
  return index === null
    ? null
    : { color: entry.color, freq: freqAxis[index], value: entry.values[index] };
}

/**
 * The inspector line and the frequency it is about: the hovered bin, else the
 * focused trace's peak, else a hint.
 */
export function inspect(
  frame: SpectrumFrame,
  bands: readonly ChartBand[],
  pinnedId: string | null,
  cursor: number | null,
): { text: string; bands: ChartBand[] } {
  const entry = focusEntry(frame.entries, pinnedId);
  const at = (freq: number, key: string, vars: Record<string, string>) => {
    const active = bandsAt(bands, freq);
    const text = t(key, { freq: formatHz(freq), ...vars });
    return {
      bands: active,
      text: active.length
        ? `${text} · ${active.map((band) => band.label).join(", ")}`
        : text,
    };
  };
  if (entry && cursor !== null && cursor < frame.freqAxis.length) {
    return at(frame.freqAxis[cursor], "spectrum.inspector_hover", {
      sensor: entry.label,
      value: formatMg(dbToMg(entry.values[cursor])),
    });
  }
  const peak = focusMarker(frame, pinnedId);
  if (!entry || !peak) {
    return { text: t("spectrum.inspector_idle"), bands: [] };
  }
  // The sensor's level as the overview and the report give it (mg, then dB
  // above its floor), not the peak bin's level on the chart.
  return at(
    peak.freq,
    pinnedId
      ? "spectrum.inspector_focus_selected"
      : "spectrum.inspector_focus_strongest",
    {
      sensor: entry.label,
      mg: formatMg(entry.peakMg),
      value: fmt(entry.strengthDb, 0),
    },
  );
}

/** A trace chip's level, its focus state, and what a click does. */
export function legendItem(entry: SeriesEntry, pinnedId: string | null) {
  const active = pinnedId === entry.id;
  const muted = pinnedId !== null && !active;
  const level = t("spectrum.legend.sensor_level", {
    value: fmt(entry.strengthDb, 0),
  });
  const state = t(
    `spectrum.legend.state_${active ? "isolated" : muted ? "inactive" : "visible"}`,
  );
  return {
    level,
    title: active
      ? t("spectrum.legend.clear_focus")
      : t("spectrum.legend.focus_series", { sensor: entry.label }),
    ariaLabel: `${entry.label}. ${state}. ${level}`,
    state: active ? "active" : muted ? "muted" : undefined,
  };
}

/** Why the chart is empty or not trustworthy right now, or null to hide. */
export function overlayMessage(input: {
  payloadError: LivePayloadProblem | null;
  hasReceivedPayload: boolean;
  wsState: WsUiState;
  hasData: boolean;
}): string | null {
  if (input.payloadError) {
    // The detail is technical English; live_transport logs it.
    return input.payloadError.kind === "server_build_failed"
      ? t("ws.payload_build_failed")
      : t("ws.payload_error");
  }
  if (input.wsState === "connecting" && !input.hasReceivedPayload) {
    return t("spectrum.loading");
  }
  if (input.wsState === "connecting" || input.wsState === "reconnecting") {
    return t("ws.connecting");
  }
  if (input.wsState === "stale") {
    return t("spectrum.stale");
  }
  return input.hasData ? null : t("spectrum.empty");
}
