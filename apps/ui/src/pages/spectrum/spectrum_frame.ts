import type {
  AdaptedSensor,
  SpectrumFrameData,
} from "../../transport/live_models";
import { amplitudeToDb } from "./scale";

/** Live spectra as chart frames on one frequency axis, and the tween between two frames. */

/** One sensor's trace, with what the server measured on it. */
export interface SeriesEntry {
  id: string;
  label: string;
  color: string;
  /** dB re 0.1 mg per bin of the frame's axis. */
  values: readonly number[];
  /** The strongest peak in mg on the report's scale; ranks the sensors as the report does. */
  peakMg: number;
  /** The frequency of the strongest peak, when there is one. */
  peakHz: number | null;
  /** The level above the sensor's noise floor. */
  strengthDb: number;
}

export interface SpectrumFrame {
  freqAxis: readonly number[];
  entries: readonly SeriesEntry[];
}

export const EMPTY_FRAME: SpectrumFrame = { freqAxis: [], entries: [] };

const TRACE_COLORS = [
  "#7c3aed",
  "#0f9d58",
  "#e07020",
  "#c5221f",
  "#007b83",
  "#8e6c00",
  "#d946ef",
];

const FREQ_EPSILON_HZ = 1e-6;

function sameAxis(left: readonly number[], right: readonly number[]): boolean {
  return (
    left === right ||
    (left.length === right.length &&
      left.every((hz, index) => Math.abs(hz - right[index]) <= FREQ_EPSILON_HZ))
  );
}

/** `values` on `axis`, linearly interpolated onto `targetAxis`; held beyond its ends. */
function resample(
  axis: readonly number[],
  values: readonly number[],
  targetAxis: readonly number[],
): readonly number[] {
  if (sameAxis(axis, targetAxis)) {
    return values;
  }
  const last = axis.length - 1;
  let lower = 0;
  return targetAxis.map((hz) => {
    while (lower < last && axis[lower + 1] < hz) {
      lower += 1;
    }
    if (lower === last) {
      return values[last];
    }
    const span = axis[lower + 1] - axis[lower];
    const alpha = Math.min(1, Math.max(0, (hz - axis[lower]) / span));
    return values[lower] + (values[lower + 1] - values[lower]) * alpha;
  });
}

/** The connected sensors' spectra as traces on the first one's frequency axis. */
export function prepareFrame(
  sensors: readonly AdaptedSensor[],
  spectra: SpectrumFrameData["sensors"],
  label: (sensor: AdaptedSensor) => string,
): SpectrumFrame {
  const entries: SeriesEntry[] = [];
  let freqAxis: readonly number[] = [];
  for (const [index, sensor] of sensors.entries()) {
    const spectrum = spectra[sensor.id];
    if (!sensor.connected || !spectrum) {
      continue;
    }
    if (!entries.length) {
      freqAxis = spectrum.freq;
    }
    entries.push({
      id: sensor.id,
      label: label(sensor),
      color: TRACE_COLORS[index % TRACE_COLORS.length],
      values: resample(spectrum.freq, spectrum.combined, freqAxis).map(
        amplitudeToDb,
      ),
      peakMg: spectrum.peak_mg,
      peakHz: spectrum.strength_metrics.top_peaks[0]?.hz ?? null,
      strengthDb: spectrum.strength_metrics.vibration_strength_db,
    });
  }
  return { freqAxis, entries };
}

/** Whether both frames hold the same traces on the same axis. */
export function canTween(from: SpectrumFrame, to: SpectrumFrame): boolean {
  return (
    from.entries.length === to.entries.length &&
    from.entries.every((entry, index) => entry.id === to.entries[index].id) &&
    sameAxis(from.freqAxis, to.freqAxis)
  );
}

/** The frame a fraction `alpha` of the way from `from` to `to` (see `canTween`). */
export function tweenFrame(
  from: SpectrumFrame,
  to: SpectrumFrame,
  alpha: number,
): SpectrumFrame {
  return {
    freqAxis: to.freqAxis,
    entries: to.entries.map((entry, series) => {
      const start = from.entries[series].values;
      return {
        ...entry,
        values: entry.values.map(
          (value, bin) => start[bin] + (value - start[bin]) * alpha,
        ),
      };
    }),
  };
}

const TWEEN_MS = 180;
const MIN_TWEEN_MS = 60;

/**
 * How long to animate towards a frame that came `intervalMs` after the last:
 * three quarters of a short interval, so a tween ends before the next frame;
 * 0 (no animation) when that is too short to see.
 */
export function tweenDurationMs(intervalMs: number): number {
  if (intervalMs >= TWEEN_MS) {
    return TWEEN_MS;
  }
  const duration = intervalMs * 0.75;
  return duration >= MIN_TWEEN_MS ? duration : 0;
}
