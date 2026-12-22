import { afterEach, beforeEach, expect, test, vi } from "vitest";

import {
  createSpectrumChart,
  type SpectrumChart,
} from "../src/pages/spectrum/spectrum_chart";
import { prepareFrame } from "../src/pages/spectrum/spectrum_frame";
import { makeSensor, makeSpectrum } from "./live_fixtures";

/** The texts and fill colors of the last draw (every draw starts with a new transform). */
let texts: string[] = [];
let textColors: Set<string> = new Set();
let draws = 0;
let frames: FrameRequestCallback[] = [];
let now = 1000;
let chart: SpectrumChart;
const theme: Record<string, string> = {};
let themeChange = new EventTarget();

function fakeContext(): CanvasRenderingContext2D {
  const state: Record<string, unknown> = {
    setTransform() {
      draws += 1;
      texts = [];
      textColors = new Set();
    },
    fillText(text: string) {
      texts.push(text);
      textColors.add(String(state["fillStyle"]));
    },
    measureText: () => ({ width: 40 }),
  };
  return new Proxy(state, {
    get: (target, key) => target[String(key)] ?? (() => undefined),
  }) as unknown as CanvasRenderingContext2D;
}

const frame = (amplitude: number) =>
  prepareFrame(
    [makeSensor("a")],
    { a: makeSpectrum({ combined: [amplitude, amplitude, amplitude] }) },
    (sensor) => sensor.name,
  );
/** Runs the animation frame that is due at `at`. */
function animate(at: number): void {
  const due = frames;
  frames = [];
  for (const run of due) {
    run(at);
  }
}

beforeEach(() => {
  frames = [];
  draws = 0;
  now = 1000;
  theme["--md-sys-color-on-surface-variant"] = "#111111";
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(
    fakeContext() as never,
  );
  vi.spyOn(performance, "now").mockImplementation(() => now);
  vi.stubGlobal("requestAnimationFrame", (run: FrameRequestCallback) =>
    frames.push(run),
  );
  vi.stubGlobal("cancelAnimationFrame", () => {
    frames = [];
  });
  vi.stubGlobal("getComputedStyle", () => ({
    getPropertyValue: (token: string) => theme[token] ?? "",
  }));
  themeChange = new EventTarget();
  vi.stubGlobal("matchMedia", () => themeChange);
  const host = document.createElement("div");
  document.body.append(host);
  chart = createSpectrumChart(host, host, {
    isolatedId: () => null,
    bands: () => [],
    focusMarker: () => null,
    live: () => true,
    onCursor: () => undefined,
  });
});

afterEach(() => {
  chart.dispose();
  document.body.replaceChildren();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

test("the canvas appears with the first trace", () => {
  chart.show({ freqAxis: [], entries: [] });
  expect(document.querySelector("canvas")).toBeNull();
  chart.show(frame(0.001));
  expect(document.querySelector("canvas")).not.toBeNull();
  expect(texts).toContain("Vibration (mg)");
});

test("a live frame animates on still axes, which fit it once it has arrived", () => {
  chart.show(frame(0.0001));
  expect(texts).not.toContain("100");
  now += 200;
  chart.show(frame(0.1));
  expect(draws).toBe(1);
  animate(now + 90);
  expect(draws).toBe(2);
  expect(texts).not.toContain("100");
  animate(now + 180);
  expect(texts).toContain("100");
  expect(frames).toEqual([]);

  // Too soon after the last one to animate: drawn at once.
  now += 50;
  chart.show(frame(0.0001));
  expect(texts).not.toContain("100");
  expect(frames).toEqual([]);
});

test("a dark or light switch redraws the axes in the new colors", () => {
  chart.show(frame(0.01));
  expect(textColors).toEqual(new Set(["#111111"]));
  theme["--md-sys-color-on-surface-variant"] = "#eeeeee";
  themeChange.dispatchEvent(new Event("change"));
  expect(textColors).toEqual(new Set(["#eeeeee"]));
  const drawn = draws;
  chart.dispose();
  themeChange.dispatchEvent(new Event("change"));
  expect(draws).toBe(drawn);
});
