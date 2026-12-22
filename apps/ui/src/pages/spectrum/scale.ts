import type { SpectrumFrame } from "./spectrum_frame";

/** The chart's scales: amplitudes as dB re 0.1 mg, axis ranges and round ticks. */

const DB_MIN = 0;
const DB_MAX = 100;
const REFERENCE_MG = 0.1;
const HEADROOM_DB = 6;
const MIN_SPAN_DB = 20;
const STEP_DB = 10;

/** A chart value (dB re 0.1 mg) back as the amplitude in mg it was drawn from. */
export function dbToMg(db: number): number {
  return REFERENCE_MG * 10 ** (db / 20);
}

function mgToDb(mg: number): number {
  return 20 * Math.log10(mg / REFERENCE_MG);
}

/**
 * The combined spectrum is the RMS over the three axes; the chart draws the
 * axes as a vector (`sqrt(x² + y² + z²)`, `sqrt(3)` times it), the scale of
 * every mg in the report: a steady tone's peak reads the mg the report gives it.
 */
const AXES_AS_VECTOR = Math.sqrt(3);

/** A combined-spectrum amplitude (g) as a chart value, within the chart's range. */
export function amplitudeToDb(ampG: number): number {
  const db = mgToDb(ampG * AXES_AS_VECTOR * 1000);
  // Not above the minimum: zero amplitude (-Infinity) too.
  return db > DB_MIN ? Math.min(DB_MAX, db) : DB_MIN;
}

export interface Range {
  min: number;
  max: number;
}

export interface Ranges {
  x: Range;
  y: Range;
}

/** Axis ranges that fit the frame's traces, with headroom above the highest peak. */
export function chartRanges({ freqAxis, entries }: SpectrumFrame): Ranges {
  const min = freqAxis[0] ?? 0;
  const max = freqAxis.at(-1) ?? 0;
  let peakDb = DB_MIN;
  for (const { values } of entries) {
    for (const value of values) {
      peakDb = Math.max(peakDb, value);
    }
  }
  const top = Math.ceil((peakDb + HEADROOM_DB) / STEP_DB) * STEP_DB;
  return {
    x: { min, max: max > min ? max : min + 1 },
    y: {
      min: DB_MIN,
      max: Math.min(DB_MAX, Math.max(DB_MIN + MIN_SPAN_DB, top)),
    },
  };
}

/** The round 1-2-5 step that splits `span` into about `count` intervals. */
function niceStep(span: number, count: number): number {
  const raw = span / count;
  const magnitude = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].find((m) => m * magnitude >= raw) ?? 10;
  return step * magnitude;
}

/** At most about `count` round frequency ticks (multiples of a 1-2-5 step) inside the range. */
export function frequencyTicks({ min, max }: Range, count: number): number[] {
  const step = niceStep(max - min, count - 1);
  const ticks: number[] = [];
  const first = Math.ceil(min / step - 1e-9);
  for (let n = first; n * step <= max + step * 1e-9; n += 1) {
    // Rounded so 0.1 steps do not print as 0.30000000000000004.
    ticks.push(Number((n * step).toPrecision(12)));
  }
  return ticks;
}

/**
 * Amplitude ticks for the dB-scaled axis, in mg: decades (0.1, 1, 10, 100 mg
 * ...), with 2 and 5 in between when the range spans few decades.
 */
export function amplitudeTicks(
  { min, max }: Range,
  maxCount: number,
): Array<{ db: number; mg: number }> {
  const low = dbToMg(min);
  const high = dbToMg(max);
  const ticks = (mantissas: readonly number[]) => {
    const out: Array<{ db: number; mg: number }> = [];
    for (
      let exponent = Math.floor(Math.log10(low));
      10 ** exponent <= high * (1 + 1e-9);
      exponent += 1
    ) {
      for (const mantissa of mantissas) {
        const mg = Number((mantissa * 10 ** exponent).toPrecision(6));
        if (mg >= low * (1 - 1e-9) && mg <= high * (1 + 1e-9)) {
          out.push({ db: mgToDb(mg), mg });
        }
      }
    }
    return out;
  };
  const detailed = ticks([1, 2, 5]);
  return detailed.length <= maxCount ? detailed : ticks([1]);
}

/** The bin nearest `hz`; null on an empty axis. */
export function closestIndex(
  freqAxis: readonly number[],
  hz: number,
): number | null {
  let best: number | null = null;
  for (const [index, freq] of freqAxis.entries()) {
    if (best === null || Math.abs(freq - hz) < Math.abs(freqAxis[best] - hz)) {
      best = index;
    }
  }
  return best;
}
