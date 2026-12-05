import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { setLanguage, translate } from "../src/i18n";
import { overlayMessage } from "../src/pages/spectrum/spectrum_model";
import { uiLogger } from "../src/ui_logger";
import { flushSignalUpdates, installWindowGlobal } from "./async_test_helpers";
import {
  installSensorSpectra,
  makeSensor,
  makeSpectrum,
  withSpectrumRendererHarness,
} from "./spectrum_canvas_renderer_test_support";

beforeEach(() => {
  installWindowGlobal();
});

afterEach(() => {
  vi.restoreAllMocks();
});

test("a chart that fails to load says so in the UI language and logs the browser's detail once", async () => {
  const warn = vi.spyOn(uiLogger, "warn").mockImplementation(() => {});
  // A hashed chunk the Pi no longer serves (it was updated, or went away).
  const failure = new TypeError(
    "Failed to fetch dynamically imported module: http://10.4.0.1/assets/spectrum_chart-abc.js",
  );
  await setLanguage("nl");
  try {
    await withSpectrumRendererHarness(
      {
        deps: { loadChartModule: () => Promise.reject(failure) },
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
        // Every frame retries the load; the log names the failure once.
        renderer.render(prepareFrame());
        await flushSignalUpdates();
        renderer.render(prepareFrame());
        await flushSignalUpdates();

        expect(state.chartLoadError.value).toBe(failure.message);
        expect(warn).toHaveBeenCalledTimes(1);
        expect(warn).toHaveBeenCalledWith(
          "The spectrum chart failed to load",
          failure,
        );
        expect(
          overlayMessage(
            {
              chartLoadError: state.chartLoadError.value,
              prepareError: null,
              payloadError: null,
              hasReceivedPayload: true,
              wsState: "connected",
              chartLoading: state.chartLoading.value,
              hasData: true,
            },
            (key, vars) => translate("nl", key, vars),
          ),
        ).toBe("De spectrumgrafiek kon niet worden geladen.");
      },
    );
  } finally {
    await setLanguage("en");
  }
});
