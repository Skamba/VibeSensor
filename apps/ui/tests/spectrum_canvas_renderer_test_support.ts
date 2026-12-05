import { type Signal, signal } from "@preact/signals";

import {
  createSpectrumFramePreparer,
  type SpectrumPreparedFrameData,
} from "../src/pages/spectrum/frame_preparer";
import type {
  SpectrumRenderer,
  SpectrumRendererDeps,
} from "../src/pages/spectrum/spectrum_renderer";
import type { SpectrumChart } from "../src/spectrum_chart";
import type {
  AdaptedSensor,
  SpectrumFrameData,
} from "../src/transport/live_models";
import {
  createElementStub,
  installDocumentStub,
} from "./spectrum_test_support";

/** The live inputs and chart status a renderer test controls. */
export interface RendererState {
  sensors: Signal<AdaptedSensor[]>;
  spectra: Signal<SpectrumFrameData>;
  chartLoading: Signal<boolean>;
  chartLoadError: Signal<string | null>;
  wsConnected: Signal<boolean>;
}
type SensorSpectrum = NonNullable<SpectrumFrameData["sensors"][string]>;

interface SensorSpectrumOptions {
  combined?: number[];
  freq?: number[];
  noiseFloorAmpG?: number;
  peakAmp?: number;
  peakHz?: number;
  peakMg?: number;
  vibrationStrengthDb?: number;
}

export interface RendererSensorFixture {
  sensor: AdaptedSensor;
  spectrum: SensorSpectrum;
}

export interface SpectrumRendererHarnessOptions {
  deps?: Partial<Omit<SpectrumRendererDeps, "dom">>;
  seedState?: (state: RendererState) => void;
}

export interface SpectrumRendererHarness {
  prepareFrame: () => SpectrumPreparedFrameData;
  renderer: SpectrumRenderer;
  state: RendererState;
}

export function makeSensor(
  id: string,
  name: string,
  overrides: Partial<AdaptedSensor> = {},
): AdaptedSensor {
  return {
    id,
    name,
    connected: true,
    mac_address: id,
    location_code: "front_right_wheel",
    last_seen_age_ms: 25,
    dropped_frames: 0,
    frame_loss_recent: false,
    frames_total: 100,
    frame_samples: 200,
    sample_rate_hz: 400,
    firmware_version: "fw-1.0.0",
    firmware_status: "unknown",
    ...overrides,
  };
}

export function makeSpectrum(
  options: SensorSpectrumOptions = {},
): SensorSpectrum {
  const freq = options.freq ?? [10, 15, 20];
  const combined = options.combined ?? [1, 0.75, 0.5];
  const peakAmp = options.peakAmp ?? combined[0] ?? 1;
  const peakHz = options.peakHz ?? freq[0] ?? 10;
  const vibrationStrengthDb = options.vibrationStrengthDb ?? 12;

  return {
    freq,
    combined,
    peak_mg: options.peakMg ?? 100,
    strength_metrics: {
      noise_floor_amp_g: options.noiseFloorAmpG ?? 0.1,
      peak_amp_g: peakAmp,
      strength_bucket: null,
      top_peaks: [
        {
          amp: peakAmp,
          hz: peakHz,
          strength_bucket: null,
          vibration_strength_db: vibrationStrengthDb,
        },
      ],
      vibration_strength_db: vibrationStrengthDb,
    },
  };
}

export function installSensorSpectra(
  state: RendererState,
  entries: readonly RendererSensorFixture[],
): void {
  state.sensors.value = entries.map((entry) => entry.sensor);
  state.spectra.value = {
    ...state.spectra.value,
    sensors: Object.fromEntries(
      entries.map((entry) => [entry.sensor.id, entry.spectrum]),
    ),
  };
}

export function getRequiredSensorSpectrum(
  state: RendererState,
  sensorId: string,
): SensorSpectrum {
  const spectrum = state.spectra.value.sensors[sensorId];
  if (!spectrum) {
    throw new Error(`Expected spectrum for ${sensorId}`);
  }
  return spectrum;
}

/** A chart module whose charts copy every `setData` call into `snapshots`. */
export function recordingChartModule(
  snapshots: number[][][],
): SpectrumRendererDeps["loadChartModule"] {
  return async () => ({
    createSpectrumChart(): SpectrumChart {
      return {
        destroy() {},
        redraw() {},
        resize() {},
        setData(data) {
          snapshots.push((data as readonly number[][]).map((row) => [...row]));
        },
        setSeriesIsolation() {},
      };
    },
  });
}

export async function withSpectrumRendererHarness(
  options: SpectrumRendererHarnessOptions,
  run: (harness: SpectrumRendererHarness) => Promise<void> | void,
): Promise<void> {
  const restoreDocument = installDocumentStub();
  const framePreparer = createSpectrumFramePreparer();
  try {
    const { createSpectrumRenderer } = await import(
      "../src/pages/spectrum/spectrum_renderer"
    );
    const state: RendererState = {
      sensors: signal([]),
      spectra: signal({ sensors: {} }),
      chartLoading: signal(false),
      chartLoadError: signal(null),
      wsConnected: signal(false),
    };
    options.seedState?.(state);
    const dom = {
      specChart: createElementStub("div"),
      specChartWrap: createElementStub("div"),
    } as unknown as SpectrumRendererDeps["dom"];
    const renderer = createSpectrumRenderer({
      dom,
      t: (key) => key,
      canTween: () => state.wsConnected.value,
      chartLoading: state.chartLoading,
      chartLoadError: state.chartLoadError,
      getBandsVisible: () => false,
      getChartBands: () => [],
      getFocusMarker: () => null,
      onCursorDataIndexChange: () => undefined,
      ...options.deps,
    });
    const prepareFrame = () =>
      framePreparer.prepare({
        sensors: state.sensors.value.map((sensor) => ({
          id: sensor.id,
          label: sensor.name,
          connected: sensor.connected,
        })),
        spectraBySensor: state.spectra.value.sensors,
      });

    await run({ prepareFrame, renderer, state });
  } finally {
    framePreparer.dispose();
    restoreDocument();
  }
}
