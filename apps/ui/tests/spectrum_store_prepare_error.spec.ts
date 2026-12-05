import { afterEach, expect, test, vi } from "vitest";

import { setLanguage } from "../src/i18n";
import { spectra } from "../src/live_store";
import { mountSpectrum, overlay } from "../src/pages/spectrum/spectrum_store";
import { uiLogger } from "../src/ui_logger";

// The settings stores the page imports start polling on import; keep them off
// the network (their failures are not what this file checks).
vi.hoisted(() => {
  globalThis.fetch = () => new Promise<Response>(() => {});
});

/** What the next prepared frame does: throw this error, or succeed (null). */
let nextFailure: Error | null = null;

vi.mock("../src/pages/spectrum/frame_preparer", () => ({
  createSpectrumFramePreparer: () => ({
    dispose() {},
    prepare() {
      if (nextFailure) {
        throw nextFailure;
      }
      return { entries: [], freqAxis: [], frame: null, hasData: true };
    },
  }),
}));

vi.mock("../src/pages/spectrum/spectrum_renderer", () => ({
  createSpectrumRenderer: () => ({
    dispose() {},
    render() {},
    refreshDecorations() {},
    setSeriesIsolation() {},
    resize() {},
  }),
}));

const PREPARE_FAILED = "A spectrum frame could not be prepared";

afterEach(async () => {
  vi.restoreAllMocks();
  await setLanguage("en");
});

/** Each new spectra frame makes the store prepare and draw it. */
function pushFrame(failure: Error | null): void {
  nextFailure = failure;
  spectra.value = { sensors: {} };
}

/** The prepare failures logged so far (other stores may log their own). */
function prepareWarnings(warn: { mock: { calls: unknown[][] } }): unknown[] {
  return warn.mock.calls
    .filter(([message]) => message === PREPARE_FAILED)
    .map(([, error]) => error);
}

test("a frame that cannot be prepared logs each new detail once and shows only catalog text", async () => {
  const warn = vi.spyOn(uiLogger, "warn").mockImplementation(() => {});
  await setLanguage("nl");
  const unmount = mountSpectrum({
    specChart: document.createElement("div"),
    specChartWrap: document.createElement("div"),
  });
  try {
    const first = new RangeError("Invalid array length");
    pushFrame(first);
    pushFrame(new RangeError("Invalid array length"));
    expect(prepareWarnings(warn)).toEqual([first]);
    expect(overlay.value).toBe("Een spectrumframe kon niet worden getekend.");

    const second = new TypeError("freq axis is not aligned");
    pushFrame(second);
    expect(prepareWarnings(warn)).toEqual([first, second]);

    pushFrame(null);
    expect(overlay.value).not.toBe(
      "Een spectrumframe kon niet worden getekend.",
    );
    // A new failure streak is logged again.
    pushFrame(second);
    expect(prepareWarnings(warn)).toEqual([first, second, second]);
    expect(overlay.value).toBe("Een spectrumframe kon niet worden getekend.");
  } finally {
    unmount();
  }
});
