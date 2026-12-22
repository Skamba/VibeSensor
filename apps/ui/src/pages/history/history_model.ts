import type { HistoryEntry, HistoryInsightsPayload } from "../../api/types";
import {
  fmt,
  fmtShortTs,
  fmtTs,
  formatInt,
  formatSpeed,
  formatSpeedRange,
} from "../../format";
import { t } from "../../i18n";
import { locationLabel } from "../../sensor_locations";

/**
 * Text and layout for the History page's runs. The diagnosis opens with the
 * PDF's page 1, which the server words in full (`owner` in the insights
 * payload); this module covers what surrounds it.
 */

/** Per-run state: the diagnosis (kept while a reload runs) and the PDF download. */
export interface RunDetail {
  summary: HistoryInsightsPayload | null;
  loading: boolean;
  error: string;
  pdfLoading: boolean;
  pdfError: string;
}

export const EMPTY_RUN_DETAIL: RunDetail = {
  summary: null,
  loading: false,
  error: "",
  pdfLoading: false,
  pdfError: "",
};

type FindingPayload = HistoryInsightsPayload["findings"][number];
type Diagnosis = HistoryInsightsPayload["diagnosis"];
type ConfidenceLevel = NonNullable<Diagnosis["confidence_level"]>;
type Tone = "success" | "warn" | "neutral";

export interface Finding {
  source: string;
  signature: string;
  confidence: string;
  tone: Tone;
  location: string;
  speedBand: string;
  /** The diagnosed finding's other orders at the same place (T2 next to T1). */
  alsoAt?: string;
  evidence: string;
}

export interface RunWarning {
  severity: string;
  title: string;
  detail?: string | null;
}

export interface HeatmapZone {
  key: string;
  label: string;
  gridArea: string;
  valueLabel: string;
  strongest: boolean;
  /** Null when the location has no measurement. */
  accent: { color: string; fillPercent: number } | null;
}

export interface HeatmapModel {
  zones: HeatmapZone[];
  extras: string[];
}

const FINDING_LIMIT = 5;
const NON_FAULT_SOURCES = new Set(["baseline_noise", "transient_impact"]);

/** A source ("wheel/tire", "body resonance") as its catalog key spells it. */
function sourceKey(source: string | null | undefined): string {
  return (source ?? "").replace(/[\s/]+/g, "_");
}

/** An EV's motor turns at the driveline order, so that source is its motor. */
function sourceLabel(
  source: string | null | undefined,
  diagnosis: Diagnosis,
): string {
  const key = sourceKey(source);
  if (!key) {
    return t("report.missing");
  }
  const electric = diagnosis.conditions.fuel_type === "EV";
  return t(
    electric && key === "driveline"
      ? "history.source.motor"
      : `history.source.${key}`,
  );
}

function levelTone(level: ConfidenceLevel | null | undefined): Tone {
  return level === "strong"
    ? "success"
    : level === "moderate"
      ? "warn"
      : "neutral";
}

/** The one confidence expression: a level word, never a percentage. */
function confidenceText(level: ConfidenceLevel | null | undefined): string {
  return level
    ? t("history.confidence", { level: t(`history.confidence_level.${level}`) })
    : "";
}

function signatureText(finding: FindingPayload): string {
  const raw = finding.frequency_hz_or_order;
  if (typeof raw === "number" && Number.isFinite(raw)) {
    return `${fmt(raw, 1)} Hz`;
  }
  return String(raw ?? "").trim() || "--";
}

function diagnosisSignature(diagnosis: Diagnosis): string {
  const parts: string[] = [];
  if (diagnosis.order_code) {
    // Not told apart without measured RPM: both orders sit at this frequency.
    const other = diagnosis.alternative?.order_code;
    parts.push(
      other ? `${diagnosis.order_code} / ${other}` : diagnosis.order_code,
    );
  }
  if (diagnosis.frequency_hz != null) {
    const at =
      diagnosis.reference_speed_kmh != null
        ? ` @ ${formatSpeed(diagnosis.reference_speed_kmh, 0)}`
        : "";
    parts.push(`${fmt(diagnosis.frequency_hz, 1)} Hz${at}`);
  }
  return parts.join(" · ") || "--";
}

/** The analysis labels speed bands "80-90 km/h" (or "80 km/h"). */
const KMH_BAND_RE = /^(\d+(?:\.\d+)?)(?:-(\d+(?:\.\d+)?))? km\/h$/;

/** A server speed-band label in the display unit; unknown shapes pass through. */
export function speedBandLabel(label: string): string {
  const match = KMH_BAND_RE.exec(label.trim());
  if (!match) {
    return label;
  }
  const low = Number(match[1]);
  return match[2] === undefined
    ? formatSpeed(low, 0)
    : (formatSpeedRange(low, Number(match[2])) ?? label);
}

function locationText(
  finding: FindingPayload,
  summary: HistoryInsightsPayload,
): string {
  // A near tie stores English display text ("ambiguous location: A / B") as
  // its location; its hotspot lists the corners it names.
  const tied = finding.location_hotspot?.ambiguous_location
    ? (finding.location_hotspot.ambiguous_locations ?? [])
    : [];
  const location =
    tied.length > 1
      ? tied.join(" / ")
      : finding.strongest_location || summary.most_likely_origin?.location;
  return location ? locationLabel(location) : t("report.missing");
}

function speedBandText(
  finding: FindingPayload,
  summary: HistoryInsightsPayload,
): string {
  const band =
    finding.strongest_speed_band || summary.most_likely_origin?.speed_band;
  return band ? speedBandLabel(band) : t("report.missing");
}

export function postAnalysisReady(run: HistoryEntry): boolean {
  return (
    run.lifecycle?.post_analysis === "ready" ||
    (run.lifecycle == null && run.status === "complete")
  );
}

export function reportReady(run: HistoryEntry): boolean {
  return (
    run.lifecycle?.report === "ready" ||
    (run.lifecycle == null && run.status === "complete")
  );
}

function durationSeconds(run: HistoryEntry, detail: RunDetail): number | null {
  const summary = detail.summary;
  const fromSummary = Number(summary?.duration_s);
  if (Number.isFinite(fromSummary) && fromSummary >= 0) {
    return fromSummary;
  }
  const startMs = Date.parse(run.start_time_utc);
  const endIso = run.end_time_utc ?? summary?.end_time_utc ?? null;
  const endMs = endIso ? Date.parse(endIso) : Number.NaN;
  return Number.isFinite(startMs) && Number.isFinite(endMs) && endMs >= startMs
    ? (endMs - startMs) / 1000
    : null;
}

/** A run started before the Pi clock was set has wrong wall times; say so instead. */
function runTime(run: HistoryEntry, iso: string): string {
  return run.start_time_unverified ? t("history.time_unknown") : fmtTs(iso);
}

export function failed(run: HistoryEntry): boolean {
  return (
    run.lifecycle?.stage === "post_analysis_degraded" || run.status === "error"
  );
}

/** The diagnosed source; with an order not told apart from another source's,
 * both (an engine order on the propshaft's rhythm without measured RPM). */
function diagnosedSource(diagnosis: Diagnosis): string {
  const source = sourceLabel(diagnosis.source, diagnosis);
  const other = diagnosis.alternative?.source;
  if (!other) {
    return source;
  }
  return t("history.source_or", {
    source,
    other: sourceLabel(other, diagnosis).toLowerCase(),
  });
}

function rawCaptureWarnings(run: HistoryEntry): RunWarning[] {
  const state =
    run.lifecycle?.raw_capture ??
    run.artifact_availability?.raw_capture ??
    "not_recorded";
  if (state === "missing") {
    return [
      {
        severity: "warn",
        title: t("history.raw_capture_missing_title"),
        detail: t("history.raw_capture_missing_detail"),
      },
    ];
  }
  const finalize = run.raw_capture_finalize;
  const status = finalize?.status;
  if (
    state !== "degraded" ||
    !finalize ||
    (status !== "enqueue_timeout" &&
      status !== "timeout" &&
      status !== "failed")
  ) {
    return [];
  }
  return [
    {
      severity: "warn",
      title: t("history.raw_capture_degraded_title"),
      detail: t(`history.raw_capture_degraded_${status}_detail`, {
        queueDepth: finalize.queue_depth ?? t("history.not_reported"),
        errorSummary: finalize.error_summary ?? t("history.not_reported"),
      }),
    },
  ];
}

const HEATMAP_POSITIONS = [
  { key: "front_left_wheel", area: "front-left" },
  { key: "front_right_wheel", area: "front-right" },
  { key: "rear_left_wheel", area: "rear-left" },
  { key: "rear_right_wheel", area: "rear-right" },
  { key: "engine_bay", area: "engine" },
  { key: "driveshaft_tunnel", area: "driveshaft" },
  { key: "driver_seat", area: "driver" },
  { key: "trunk", area: "trunk" },
] as const;

/** Heatmap keys of the locations a sensor was assigned to when the run started. */
function assignedLocationKeys(
  metadata: HistoryInsightsPayload["metadata"],
): Set<string> {
  const { sensor_snapshots: snapshots } = metadata;
  const keys = new Set<string>();
  for (const snapshot of Array.isArray(snapshots) ? snapshots : []) {
    if (
      typeof snapshot !== "object" ||
      snapshot === null ||
      Array.isArray(snapshot)
    ) {
      continue;
    }
    const { location_code: code } = snapshot;
    if (typeof code === "string" && code.trim()) {
      keys.add(code);
    }
  }
  return keys;
}

export function buildHeatmap(summary: HistoryInsightsPayload): HeatmapModel {
  const assigned = assignedLocationKeys(summary.metadata);
  const metric = new Map<string, number>();
  const labels = new Map<string, string>();
  for (const row of summary.sensor_intensity_by_location ?? []) {
    // The server's location code places the row; a location it has no code
    // for is listed under the diagram by its name.
    const key = row.location_code || String(row.location ?? "").trim();
    const value = Number(
      row.p95_intensity_db ?? row.mean_intensity_db ?? row.max_intensity_db,
    );
    if (key && Number.isFinite(value)) {
      metric.set(key, value);
    }
    const label = String(row.location ?? "").trim();
    if (key && label) {
      labels.set(key, locationLabel(label));
    }
  }
  const min = Math.min(...metric.values());
  const max = Math.max(...metric.values());
  const zones = HEATMAP_POSITIONS.map((point) => {
    const value = metric.get(point.key);
    const label = locationLabel(point.key);
    if (value === undefined) {
      return {
        key: point.key,
        label,
        gridArea: point.area,
        // "missing" only when a sensor there sent nothing; most spots simply have none.
        valueLabel: t(
          assigned.has(point.key)
            ? "report.missing"
            : "history.heatmap_no_sensor",
        ),
        strongest: false,
        accent: null,
      };
    }
    // Among the measured locations; a lone or level one sits mid-scale.
    const norm = max > min ? (value - min) / (max - min) : value > 0 ? 0.5 : 0;
    return {
      key: point.key,
      label,
      gridArea: point.area,
      valueLabel: `${fmt(value, 1)} dB`,
      strongest: value === max,
      accent: {
        // Blue (cold) to red (hot).
        color: `hsl(${Math.round(212 - norm * 190)} 76% 48%)`,
        fillPercent: Math.round(norm * 100),
      },
    };
  });
  const known = new Set<string>(HEATMAP_POSITIONS.map((point) => point.key));
  const extras = [...metric.entries()]
    .filter(([key]) => !known.has(key))
    .map(
      ([key, value]) =>
        `${labels.get(key) ?? locationLabel(key)} · ${fmt(value, 1)} dB`,
    );
  return { zones, extras };
}

/** The row's title after the date: the result, or where the run is. */
function rowResult(run: HistoryEntry, detail: RunDetail): string {
  const owner = detail.summary?.owner;
  if (owner) {
    return owner.verdict === "fault" && owner.level_word
      ? `${owner.result} · ${owner.level_word}`
      : owner.result;
  }
  if (failed(run)) {
    return t("history.row_status.error");
  }
  if (run.lifecycle?.stage === "recording" || run.status === "recording") {
    return t("history.row_status.recording");
  }
  if (!postAnalysisReady(run)) {
    return t("history.row_status.analyzing");
  }
  return detail.error && !detail.loading
    ? t("history.row_status.unavailable")
    : t("history.row_summary_loading");
}

/** Run length as m:ss. */
function durationText(seconds: number): string {
  const whole = Math.round(seconds);
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}`;
}

/** Date and result: "7 Oct 17:53 · Front-left wheel · Moderate". */
export function runTitle(run: HistoryEntry, detail: RunDetail): string {
  const started = run.start_time_unverified
    ? t("history.date_unknown")
    : fmtShortTs(run.start_time_utc);
  return `${started} · ${rowResult(run, detail)}`;
}

/** Car name and duration. */
export function runSubtitle(run: HistoryEntry, detail: RunDetail): string {
  const car = run.car_name?.trim() || t("history.car_missing");
  const duration = durationSeconds(run, detail);
  return duration === null ? car : `${car} · ${durationText(duration)}`;
}

/** The diagnosis' other orders from the same source at the same place (the
 * wheel's T2 next to its T1): harmonics of the one fault, not other causes. */
function harmonics(diagnosis: Diagnosis): Diagnosis["order_findings"] {
  if (!diagnosis.source || !diagnosis.location) {
    return [];
  }
  return diagnosis.order_findings.filter(
    (row) =>
      row.finding_id !== diagnosis.finding_id &&
      row.source === diagnosis.source &&
      row.location === diagnosis.location,
  );
}

/** The finding the diagnosis names, for the workshop; null without a fault. */
export function diagnosedFinding(
  summary: HistoryInsightsPayload,
): Finding | null {
  const { diagnosis } = summary;
  if (diagnosis.verdict === "no_fault" || !diagnosis.source) {
    return null;
  }
  const also = harmonics(diagnosis).map((row) =>
    row.frequency_hz == null
      ? row.order_code
      : `${row.order_code} (${fmt(row.frequency_hz, 1)} Hz)`,
  );
  const finding = summary.findings.find(
    (item) => item.finding_id === diagnosis.finding_id,
  );
  return {
    source: diagnosedSource(diagnosis),
    signature: diagnosisSignature(diagnosis),
    confidence: confidenceText(diagnosis.confidence_level),
    tone: levelTone(diagnosis.confidence_level),
    location: diagnosis.location
      ? locationLabel(diagnosis.location)
      : t("report.missing"),
    speedBand:
      formatSpeedRange(diagnosis.speed_min_kmh, diagnosis.speed_max_kmh) ??
      t("report.missing"),
    alsoAt: also.length
      ? t("history.also_at", { orders: also.join(", ") })
      : undefined,
    evidence: finding?.evidence_summary ?? "",
  };
}

/** The other candidates, without the diagnosed finding and its harmonics. */
export function otherFindings(summary: HistoryInsightsPayload): Finding[] {
  const { diagnosis } = summary;
  if (diagnosis.verdict === "no_fault") {
    return [];
  }
  const skip = new Set([
    diagnosis.finding_id,
    ...harmonics(diagnosis).map((row) => row.finding_id),
  ]);
  return summary.findings
    .slice(0, FINDING_LIMIT)
    .filter(
      (finding) =>
        !skip.has(finding.finding_id) &&
        !NON_FAULT_SOURCES.has(finding.suspected_source),
    )
    .map((finding) => ({
      source: sourceLabel(finding.suspected_source, diagnosis),
      signature: signatureText(finding),
      confidence: confidenceText(finding.confidence_level),
      tone: levelTone(finding.confidence_level),
      location: locationText(finding, summary),
      speedBand: speedBandText(finding, summary),
      evidence: finding.evidence_summary,
    }));
}

/** What the reader should know about the run's data, raw capture first. */
export function runWarnings(
  run: HistoryEntry,
  summary: HistoryInsightsPayload | null,
): RunWarning[] {
  return [...rawCaptureWarnings(run), ...(summary?.warnings ?? [])];
}

/** The details footer: the run's identity and size, said once. */
export function runFacts(
  run: HistoryEntry,
  detail: RunDetail,
): Array<{ label: string; value: string }> {
  const summary = detail.summary;
  const duration = durationSeconds(run, detail);
  const facts = [
    { label: t("report.run_id"), value: run.run_id },
    { label: t("history.started"), value: runTime(run, run.start_time_utc) },
  ];
  if (run.end_time_utc) {
    facts.push({
      label: t("history.ended"),
      value: runTime(run, run.end_time_utc),
    });
  }
  if (duration !== null) {
    facts.push({
      label: t("history.summary_size"),
      value: `${fmt(duration, 1)} s`,
    });
  }
  if (summary) {
    facts.push({
      label: t("history.summary_sensor_count"),
      value: formatInt(summary.sensor_count_used),
    });
  }
  facts.push({
    label: t("history.raw_samples"),
    value:
      run.raw_sample_count == null ? "--" : formatInt(run.raw_sample_count),
  });
  return facts;
}
