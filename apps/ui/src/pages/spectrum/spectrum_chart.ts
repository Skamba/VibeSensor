import { fmt } from "../../format";
import { t } from "../../i18n";
import {
  amplitudeTicks,
  chartRanges,
  closestIndex,
  frequencyTicks,
  type Range,
  type Ranges,
} from "./scale";
import {
  canTween,
  EMPTY_FRAME,
  type SeriesEntry,
  type SpectrumFrame,
  tweenDurationMs,
  tweenFrame,
} from "./spectrum_frame";
import { type ChartBand, type FocusMarker, formatHz } from "./spectrum_model";

/** Draws spectrum frames on a canvas, tweening between live ones. */

const HEIGHT = 360;
const MIN_WIDTH = 320;
const MARGIN = { left: 54, right: 16, top: 16, bottom: 36 };
const FONT = "12px system-ui, sans-serif";
const X_TICK_COUNT = 6;
// Up to 7 amplitude ticks keeps 1-2-5 steps for a range of two decades.
const Y_TICK_COUNT = 7;

/** What the chart draws besides the traces, read at every draw. */
export interface SpectrumChartView {
  /** The only trace to draw; null draws all. */
  isolatedId(): string | null;
  /** The order bands to draw; none while they are hidden. */
  bands(): readonly ChartBand[];
  focusMarker(): FocusMarker | null;
  /** Tweening only makes sense while frames arrive live. */
  live(): boolean;
  onCursor(index: number | null): void;
}

export interface SpectrumChart {
  show(frame: SpectrumFrame): void;
  redraw(): void;
  dispose(): void;
}

/** The theme's chart colors. */
function readColors() {
  const style = getComputedStyle(document.documentElement);
  const read = (token: string) => style.getPropertyValue(token).trim();
  return {
    surface: read("--md-sys-color-surface-container"),
    muted: read("--md-sys-color-on-surface-variant"),
    grid: read("--chart-grid"),
    tooltipBg: read("--tooltip-bg"),
    tooltipFg: read("--tooltip-fg"),
  };
}

/** A chart in `host`, as wide as `wrap`; the canvas appears with the first trace. */
export function createSpectrumChart(
  host: HTMLElement,
  wrap: HTMLElement,
  view: SpectrumChartView,
): SpectrumChart {
  const canvas = document.createElement("canvas");
  canvas.className = "spectrum-canvas";
  canvas.style.display = "block";
  canvas.style.height = `${HEIGHT}px`;
  canvas.style.touchAction = "none";
  const ctx = canvas.getContext("2d") as CanvasRenderingContext2D;
  const plot = {
    left: MARGIN.left,
    top: MARGIN.top,
    width: 0,
    height: HEIGHT - MARGIN.top - MARGIN.bottom,
  };

  let colors = readColors();
  let width = measureWidth();
  let shown: SpectrumFrame = EMPTY_FRAME;
  let ranges: Ranges | null = null;
  let cursor: number | null = null;
  let lastFrameAt = Number.NEGATIVE_INFINITY;
  let animation = 0;

  function measureWidth(): number {
    return Math.max(MIN_WIDTH, Math.floor(wrap.getBoundingClientRect().width));
  }

  function show(next: SpectrumFrame): void {
    cancelAnimationFrame(animation);
    if (!next.entries.length) {
      shown = next;
      draw(false);
      return;
    }
    if (!canvas.isConnected) {
      host.replaceChildren(canvas);
    }
    const start = performance.now();
    const duration = tweenDurationMs(start - lastFrameAt);
    lastFrameAt = start;
    const from = shown;
    if (!view.live() || duration === 0 || !canTween(from, next)) {
      shown = next;
      draw(true);
      return;
    }
    const step = (now: number) => {
      const alpha = Math.max(0, (now - start) / duration);
      if (alpha >= 1) {
        shown = next;
        draw(true);
        return;
      }
      // The axes hold still while the traces move.
      shown = tweenFrame(from, next, alpha);
      draw(false);
      animation = requestAnimationFrame(step);
    };
    animation = requestAnimationFrame(step);
  }

  function draw(rescale: boolean): void {
    if (!canvas.isConnected) {
      return;
    }
    const isolatedId = view.isolatedId();
    const visible = isolatedId
      ? shown.entries.filter((entry) => entry.id === isolatedId)
      : shown.entries;
    if (rescale || ranges === null) {
      ranges = chartRanges({ freqAxis: shown.freqAxis, entries: visible });
    }
    const dpr = window.devicePixelRatio || 1;
    canvas.style.width = `${width}px`;
    // Setting the size also clears the canvas.
    canvas.width = Math.floor(width * dpr);
    canvas.height = Math.floor(HEIGHT * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.font = FONT;
    plot.width = width - MARGIN.left - MARGIN.right;

    const project = (
      value: number,
      range: Range,
      start: number,
      span: number,
    ) => start + ((value - range.min) / (range.max - range.min)) * span;
    const { x: xRange, y: yRange } = ranges;
    const x = (hz: number) => project(hz, xRange, plot.left, plot.width);
    const y = (db: number) =>
      project(db, yRange, plot.top + plot.height, -plot.height);

    drawAxes(ranges, x, y);
    drawTraces(visible, x, y);
    drawCursor(visible[0], x, y);
    drawBands(x);
    drawFocusMarker(x, y);
  }

  type Project = (value: number) => number;

  function line(x1: number, y1: number, x2: number, y2: number): void {
    ctx.beginPath();
    ctx.moveTo(x1, y1);
    ctx.lineTo(x2, y2);
    ctx.stroke();
  }

  function drawAxes(ranges: Ranges, x: Project, y: Project): void {
    const { left, top } = plot;
    const right = left + plot.width;
    const bottom = top + plot.height;
    ctx.strokeStyle = colors.grid;
    ctx.fillStyle = colors.muted;
    ctx.lineWidth = 1;
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    for (const hz of frequencyTicks(ranges.x, X_TICK_COUNT)) {
      line(x(hz), top, x(hz), bottom);
      ctx.fillText(fmt(hz, Number.isInteger(hz) ? 0 : 1), x(hz), bottom + 6);
    }
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    for (const { db, mg } of amplitudeTicks(ranges.y, Y_TICK_COUNT)) {
      line(left, y(db), right, y(db));
      ctx.fillText(fmt(mg, mg < 1 ? 1 : 0), left - 8, y(db));
    }
    ctx.textAlign = "center";
    ctx.textBaseline = "bottom";
    ctx.fillText(t("chart.axis.hz"), left + plot.width / 2, bottom + 28);
    ctx.save();
    ctx.translate(14, top + plot.height / 2);
    ctx.rotate(-Math.PI / 2);
    ctx.textBaseline = "top";
    ctx.fillText(t("chart.axis.amplitude"), 0, 0);
    ctx.restore();
  }

  function drawTraces(
    entries: readonly SeriesEntry[],
    x: Project,
    y: Project,
  ): void {
    ctx.lineJoin = "round";
    ctx.lineCap = "round";
    ctx.lineWidth = 2;
    for (const entry of entries) {
      ctx.strokeStyle = entry.color;
      ctx.beginPath();
      for (const [index, hz] of shown.freqAxis.entries()) {
        ctx.lineTo(x(hz), y(entry.values[index]));
      }
      ctx.stroke();
    }
    ctx.lineJoin = "miter";
    ctx.lineCap = "butt";
  }

  function drawCursor(
    entry: SeriesEntry | undefined,
    x: Project,
    y: Project,
  ): void {
    if (cursor === null || !entry || cursor >= shown.freqAxis.length) {
      return;
    }
    const at = x(shown.freqAxis[cursor]);
    ctx.strokeStyle = colors.muted;
    ctx.lineWidth = 1;
    ctx.setLineDash([4, 4]);
    line(at, plot.top, at, plot.top + plot.height);
    ctx.setLineDash([]);
    ctx.fillStyle = colors.surface;
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.arc(at, y(entry.values[cursor]), 4, 0, Math.PI * 2);
    ctx.fill();
    ctx.stroke();
  }

  function drawBands(x: Project): void {
    ctx.lineWidth = 1;
    for (const band of view.bands()) {
      const left = x(band.min_hz);
      const bandWidth = Math.max(1, x(band.max_hz) - left);
      ctx.fillStyle = band.color;
      ctx.fillRect(left, plot.top, bandWidth, plot.height);
      ctx.strokeStyle = band.color;
      ctx.strokeRect(left, plot.top, bandWidth, plot.height);
    }
  }

  /** The focused trace's peak: a dashed line, a dot and its frequency. */
  function drawFocusMarker(x: Project, y: Project): void {
    const marker = view.focusMarker();
    if (!marker) {
      return;
    }
    const at = x(marker.freq);
    ctx.strokeStyle = marker.color;
    ctx.fillStyle = marker.color;
    ctx.lineWidth = 1.5;
    ctx.setLineDash([5, 4]);
    line(at, plot.top, at, plot.top + plot.height);
    ctx.setLineDash([]);
    ctx.beginPath();
    ctx.arc(at, y(marker.value), 4, 0, Math.PI * 2);
    ctx.fill();

    const label = `${formatHz(marker.freq)} Hz`;
    const paddingX = 6;
    const labelHeight = 20;
    const labelTop = plot.top + 8;
    const labelWidth = ctx.measureText(label).width + paddingX * 2;
    const labelLeft = Math.max(
      plot.left,
      Math.min(at - labelWidth / 2, plot.left + plot.width - labelWidth),
    );
    ctx.fillStyle = colors.tooltipBg;
    ctx.fillRect(labelLeft, labelTop, labelWidth, labelHeight);
    ctx.fillStyle = colors.tooltipFg;
    ctx.textAlign = "start";
    ctx.textBaseline = "middle";
    ctx.fillText(label, labelLeft + paddingX, labelTop + labelHeight / 2);
  }

  function moveCursor(index: number | null): void {
    if (index !== cursor) {
      cursor = index;
      view.onCursor(index);
      draw(false);
    }
  }

  canvas.addEventListener("pointermove", (event) => {
    const rect = canvas.getBoundingClientRect();
    const across = (event.clientX - rect.left - plot.left) / plot.width;
    const down = (event.clientY - rect.top - plot.top) / plot.height;
    const inside = across >= 0 && across <= 1 && down >= 0 && down <= 1;
    moveCursor(
      inside && ranges
        ? closestIndex(
            shown.freqAxis,
            ranges.x.min + across * (ranges.x.max - ranges.x.min),
          )
        : null,
    );
  });
  canvas.addEventListener("pointerleave", () => moveCursor(null));

  const resizes = new ResizeObserver(() => {
    const next = measureWidth();
    if (next !== width) {
      width = next;
      draw(true);
    }
  });
  resizes.observe(wrap);

  // The colors live in the canvas, so a theme switch needs a new drawing.
  const darkTheme = matchMedia("(prefers-color-scheme: dark)");
  const onThemeChange = () => {
    colors = readColors();
    draw(false);
  };
  darkTheme.addEventListener("change", onThemeChange);

  return {
    show,
    redraw: () => draw(false),
    dispose() {
      cancelAnimationFrame(animation);
      resizes.disconnect();
      darkTheme.removeEventListener("change", onThemeChange);
      host.replaceChildren();
    },
  };
}
