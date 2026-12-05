import { beforeEach, describe, expect, test } from "vitest";
import { convertSpectrumAmplitudesToDbInPlace } from "../src/spectrum";
import { flushSignalUpdates, installWindowGlobal } from "./async_test_helpers";
import {
  getRequiredSensorSpectrum,
  installSensorSpectra,
  makeSensor,
  makeSpectrum,
  recordingChartModule,
  withSpectrumRendererHarness,
} from "./spectrum_canvas_renderer_test_support";

/** The chart's dB series for these amplitudes. */
function dbOf(amplitudes: number[]): number[] {
  const values = [...amplitudes];
  convertSpectrumAmplitudesToDbInPlace(values);
  return values;
}

describe("createSpectrumRenderer cache reuse", () => {
  beforeEach(() => {
    installWindowGlobal();
  });

  test("updates chart data when only spectrum values change", async () => {
    const setDataSnapshots: number[][][] = [];

    await withSpectrumRendererHarness(
      {
        deps: { loadChartModule: recordingChartModule(setDataSnapshots) },
        seedState(state) {
          installSensorSpectra(state, [
            {
              sensor: makeSensor("sensor-a", "Front Right Wheel"),
              spectrum: makeSpectrum(),
            },
          ]);
        },
      },
      async ({ prepareFrame, renderer, state }) => {
        const firstPrepared = prepareFrame();
        renderer.render(firstPrepared);
        await flushSignalUpdates();

        state.spectra.value = {
          sensors: {
            "sensor-a": {
              ...getRequiredSensorSpectrum(state, "sensor-a"),
              combined: [0.9, 0.7, 0.45],
            },
          },
        };

        const nextPrepared = prepareFrame();
        renderer.render(nextPrepared);
        await flushSignalUpdates();

        expect(setDataSnapshots).toHaveLength(2);
        expect(setDataSnapshots.at(-1)?.[1]).toEqual(dbOf([0.9, 0.7, 0.45]));
      },
    );
  });

  test("updates chart data when the frame shape changes", async () => {
    const setDataSnapshots: number[][][] = [];

    await withSpectrumRendererHarness(
      {
        deps: { loadChartModule: recordingChartModule(setDataSnapshots) },
        seedState(state) {
          state.wsConnected.value = true;
          installSensorSpectra(state, [
            {
              sensor: makeSensor("sensor-a", "Front Right Wheel"),
              spectrum: makeSpectrum(),
            },
          ]);
        },
      },
      async ({ prepareFrame, renderer, state }) => {
        renderer.render(prepareFrame());
        await flushSignalUpdates();

        state.spectra.value = {
          sensors: {
            "sensor-a": {
              ...getRequiredSensorSpectrum(state, "sensor-a"),
              freq: [10, 20, 30, 40],
              combined: [1, 0.7, 0.4, 0.2],
            },
          },
        };

        renderer.render(prepareFrame());
        await flushSignalUpdates();

        expect(setDataSnapshots).toHaveLength(2);
        expect(setDataSnapshots.at(-1)?.[0]).toEqual([10, 20, 30, 40]);
        expect(setDataSnapshots.at(-1)?.[1]).toEqual(dbOf([1, 0.7, 0.4, 0.2]));
      },
    );
  });
});
