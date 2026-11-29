import { convertSpectrumAmplitudesToDbInPlace } from "../../spectrum";
import { chartSeriesPalette } from "../../theme";
import type { SpectrumSensorData } from "../../transport/live_models";
import type { SpectrumHeavyFrame } from "./spectrum_animation";
import {
  freqGridsMatch,
  type NumericSeries as SpectrumNumericSeries,
  type SeriesEntry as SpectrumSeriesEntry,
} from "./spectrum_model";

const EMPTY_FREQ_AXIS: number[] = [];

export interface SpectrumFramePreparationSensor {
  id: string;
  /** The trace's legend text (see `sensorLabel`). */
  label: string;
  connected: boolean;
}

export interface SpectrumFramePreparationInput {
  sensors: readonly SpectrumFramePreparationSensor[];
  spectraBySensor: Record<string, SpectrumSensorData | undefined>;
}

export interface SpectrumPreparedFrameData {
  entries: SpectrumSeriesEntry[];
  freqAxis: SpectrumNumericSeries;
  frame: SpectrumHeavyFrame | null;
  hasData: boolean;
}

interface PreparedSpectrumCacheEntry {
  sourceCombined: readonly number[];
  sourceFreq: readonly number[];
  sourceLength: number;
  targetFreq: readonly number[];
  values: number[];
}

export interface SpectrumFramePreparer {
  dispose(): void;
  prepare(input: SpectrumFramePreparationInput): SpectrumPreparedFrameData;
}

export function createSpectrumFramePreparer(): SpectrumFramePreparer {
  const preparedSpectrumCache = new Map<string, PreparedSpectrumCacheEntry>();

  function dispose(): void {
    preparedSpectrumCache.clear();
  }

  function prepare(
    input: SpectrumFramePreparationInput,
  ): SpectrumPreparedFrameData {
    const entries: SpectrumSeriesEntry[] = [];
    let targetFreq: number[] = [];

    for (const [index, sensor] of input.sensors.entries()) {
      if (!sensor?.connected) {
        continue;
      }
      const spectrum = input.spectraBySensor[sensor.id];
      if (!spectrum || !Array.isArray(spectrum.combined)) {
        continue;
      }
      const sensorFreq =
        Array.isArray(spectrum.freq) && spectrum.freq.length
          ? spectrum.freq
          : EMPTY_FREQ_AXIS;
      const length = Math.min(sensorFreq.length, spectrum.combined.length);
      if (!length) {
        continue;
      }

      if (!targetFreq.length) {
        targetFreq =
          sensorFreq.length === length
            ? sensorFreq
            : sensorFreq.slice(0, length);
      }

      const preparedValues = getPreparedSpectrumValues(
        sensor.id,
        spectrum.combined,
        sensorFreq,
        length,
        targetFreq,
      );
      if (!preparedValues.length) {
        continue;
      }

      entries.push({
        id: sensor.id,
        label: sensor.label,
        color: colorForSensor(index),
        values: preparedValues,
      });
    }

    if (!targetFreq.length || !entries.length) {
      return {
        entries: [],
        freqAxis: [],
        frame: null,
        hasData: false,
      };
    }

    let minLen = targetFreq.length;
    const seriesIds = new Array<string>(entries.length);
    const frameValues = new Array<SpectrumNumericSeries>(entries.length);
    for (let index = 0; index < entries.length; index += 1) {
      const entry = entries[index];
      seriesIds[index] = entry.id;
      frameValues[index] = entry.values;
      if (entry.values.length < minLen) {
        minLen = entry.values.length;
      }
    }
    if (minLen < targetFreq.length) {
      targetFreq = targetFreq.slice(0, minLen);
      for (let index = 0; index < frameValues.length; index += 1) {
        const frameValuesEntry = frameValues[index];
        const entry = entries[index];
        if (!frameValuesEntry || !entry || frameValuesEntry.length === minLen) {
          continue;
        }
        const trimmedValues = sliceSeries(frameValuesEntry, minLen);
        frameValues[index] = trimmedValues;
        entry.values = trimmedValues;
      }
    }
    const frame: SpectrumHeavyFrame = {
      seriesIds,
      freq: targetFreq,
      values: frameValues,
    };

    return {
      entries,
      freqAxis: frame.freq,
      frame,
      hasData: true,
    };
  }

  function getPreparedSpectrumValues(
    sensorId: string,
    combined: readonly number[],
    sensorFreq: readonly number[],
    sourceLength: number,
    targetFreq: readonly number[],
  ): number[] {
    const cached = preparedSpectrumCache.get(sensorId);
    if (
      cached &&
      cached.sourceCombined === combined &&
      cached.sourceFreq === sensorFreq &&
      cached.sourceLength === sourceLength &&
      cached.targetFreq.length === targetFreq.length &&
      (cached.targetFreq === targetFreq ||
        freqGridsMatch(cached.targetFreq, targetFreq, targetFreq.length))
    ) {
      return cached.values;
    }

    const needsInterpolation =
      sensorFreq.length !== targetFreq.length ||
      !freqGridsMatch(sensorFreq, targetFreq, sourceLength);
    const preparedValues = needsInterpolation
      ? interpolateToTarget(sensorFreq, combined, targetFreq, sourceLength)
      : combined.slice(0, sourceLength);

    if (!preparedValues.length) {
      preparedSpectrumCache.delete(sensorId);
      return preparedValues;
    }

    convertSpectrumAmplitudesToDbInPlace(preparedValues);
    preparedSpectrumCache.set(sensorId, {
      sourceCombined: combined,
      sourceFreq: sensorFreq,
      sourceLength,
      targetFreq,
      values: preparedValues,
    });
    return preparedValues;
  }

  return {
    dispose,
    prepare,
  };
}

function colorForSensor(index: number): string {
  return chartSeriesPalette[index % chartSeriesPalette.length];
}

function sliceSeries(
  values: SpectrumNumericSeries,
  endExclusive: number,
): number[] {
  return Array.from(values.slice(0, endExclusive));
}

function interpolateToTarget(
  sensorFreq: readonly number[],
  combined: readonly number[],
  targetFreq: readonly number[],
  sourceLength: number,
): number[] {
  const output = new Array<number>(targetFreq.length);
  let sourceIndex = 0;
  for (let targetIndex = 0; targetIndex < targetFreq.length; targetIndex += 1) {
    const targetHz = targetFreq[targetIndex];
    while (
      sourceIndex + 1 < sourceLength &&
      sensorFreq[sourceIndex + 1] !== undefined &&
      sensorFreq[sourceIndex + 1] < targetHz
    ) {
      sourceIndex += 1;
    }

    const lowerFreq = sensorFreq[sourceIndex];
    const lowerValue = combined[sourceIndex];
    const upperIndex = Math.min(sourceIndex + 1, sourceLength - 1);
    const upperFreq = sensorFreq[upperIndex];
    const upperValue = combined[upperIndex];
    if (
      lowerFreq === undefined ||
      lowerValue === undefined ||
      upperFreq === undefined ||
      upperValue === undefined
    ) {
      output[targetIndex] = Number.NaN;
      continue;
    }
    if (upperFreq <= lowerFreq || upperIndex === sourceIndex) {
      output[targetIndex] = lowerValue;
      continue;
    }
    const alpha = Math.min(
      1,
      Math.max(0, (targetHz - lowerFreq) / (upperFreq - lowerFreq)),
    );
    output[targetIndex] = lowerValue + (upperValue - lowerValue) * alpha;
  }
  return output;
}
