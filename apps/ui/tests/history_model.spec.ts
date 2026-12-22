import { afterEach, expect, test, vi } from "vitest";
import type { HistoryEntry, HistoryInsightsPayload } from "../src/api/types";
import { fmtShortTs, fmtTs, speedUnit } from "../src/format";
import {
  buildDetails,
  buildHeatmap,
  buildRow,
  EMPTY_RUN_DETAIL,
  heatColor,
  normalizeUnit,
  type RunDetail,
  sourceLabel,
  speedBandLabel,
} from "../src/pages/history/history_model";
import { useCatalog } from "./echo_i18n";
import {
  makeDiagnosis,
  makeHistoryFinding,
  makeHistoryInsightsPayload,
  makeLocationIntensityRow,
  makeOwnerPage,
} from "./history_payload_test_support";

vi.mock("../src/i18n", async (original) =>
  (await import("./echo_i18n")).withEchoT(await original()),
);

afterEach(() => {
  speedUnit.value = "kmh";
});

type RawCaptureState = NonNullable<HistoryEntry["lifecycle"]>["raw_capture"];

function historyListRun(
  runId: string,
  rawCapture: RawCaptureState = "not_recorded",
): HistoryEntry {
  return {
    run_id: runId,
    start_time_utc: "2026-01-01T00:00:00Z",
    end_time_utc: "2026-01-01T00:00:12Z",
    raw_sample_count: 9600,
    status: "complete",
    car_name: "Track Car",
    error_message: null,
    lifecycle: {
      stage: "post_analysis_ready",
      raw_capture: rawCapture,
      post_analysis: "ready",
      report: "ready",
    },
  } as HistoryEntry;
}

function populatedInsights(runId: string): HistoryInsightsPayload {
  return makeHistoryInsightsPayload({
    run_id: runId,
    start_time_utc: "2026-01-01T00:00:00Z",
    end_time_utc: "2026-01-01T00:00:12Z",
    duration_s: 72.3,
    sensor_count_used: 2,
    diagnosis: makeDiagnosis({
      verdict: "fault",
      confidence_level: "strong",
      finding_id: "finding-1",
      source: "wheel/tire",
      location: "Front Right Wheel",
      zone: "front_right_wheel",
      order_code: "T1",
      frequency_hz: 12.1,
      reference_speed_kmh: 85,
      speed_min_kmh: 63,
      speed_max_kmh: 105,
    }),
    most_likely_origin: {
      suspected_source: "wheel/tire",
      location: "Front Right Wheel",
      speed_band: "80-100 km/h",
      explanation: "Most likely wheel-tire contribution.",
    },
    findings: [
      makeHistoryFinding({
        suspected_source: "wheel/tire",
        confidence: 0.92,
        confidence_level: "strong",
        strongest_location: "Front Right Wheel",
        strongest_speed_band: "80-100 km/h",
        frequency_hz_or_order: 32,
        evidence_summary: "Front-right wheel imbalance",
      }),
      makeHistoryFinding({
        finding_id: "finding-2",
        suspected_source: "driveline",
        confidence: 0.61,
        confidence_level: "moderate",
        strongest_location: "Driveshaft Tunnel",
        strongest_speed_band: "60-80 km/h",
        frequency_hz_or_order: 18.5,
        evidence_summary: "Secondary driveline contribution",
      }),
      makeHistoryFinding({
        finding_id: "finding-3",
        suspected_source: "engine",
        confidence: 0.44,
        confidence_level: "moderate",
        strongest_location: "Engine Bay",
        strongest_speed_band: "idle",
        frequency_hz_or_order: 12.5,
        evidence_summary: "Engine harmonics remain visible",
      }),
      makeHistoryFinding({
        finding_id: "finding-4",
        suspected_source: "body resonance",
        confidence: 0.27,
        confidence_level: "weak",
        strongest_location: "Driver Seat",
        strongest_speed_band: "100-120 km/h",
        frequency_hz_or_order: 9.2,
        evidence_summary: "Cabin resonance remains possible",
      }),
    ],
    warnings: [
      {
        applies_to: "run",
        code: "speed-gap",
        severity: "warn",
        title: "history.warning.speed_gap",
        detail: "Gap",
      },
    ],
    sensor_intensity_by_location: [
      makeLocationIntensityRow({
        location: "Front Right Wheel",
        location_code: "front_right_wheel",
        p95_intensity_db: 32,
      }),
      makeLocationIntensityRow({
        location: "Driveshaft Tunnel",
        location_code: "driveshaft_tunnel",
        p95_intensity_db: 25.5,
      }),
      makeLocationIntensityRow({
        location: "custom bracket",
        location_code: null,
        p95_intensity_db: 21.1,
      }),
    ],
  });
}

function loaded(summary: HistoryInsightsPayload): RunDetail {
  return { ...EMPTY_RUN_DETAIL, summary };
}

/** The run's start as its title and its footer write it. */
const STARTED = "2026-01-01T00:00:00Z";
const TITLE_TIME = fmtShortTs(STARTED);

/** The workshop findings behind "More details". */
function moreFindings(run: HistoryEntry, detail: RunDetail) {
  const more = buildDetails(run, detail).more;
  if (!more) {
    throw new Error("expected a diagnosis");
  }
  return more.findings;
}

test("titles a run by its date and the server's result, and opens with the PDF's page 1", () => {
  const run = historyListRun("run-001", "missing");
  const summary = populatedInsights("run-001");
  const row = buildRow(run, loaded(summary), true);
  expect(row.title).toBe(`${TITLE_TIME} · Front-left wheel · Moderate`);
  // The car is secondary; the run ID is never in the row.
  expect(row.subtitle).toBe("Track Car · 1:12");
  expect(`${row.title} ${row.subtitle} ${row.toggleTitle}`).not.toContain(
    "run-001",
  );
  expect(row.chips).toEqual([]);
  expect(row.reportPendingHint).toBeNull();

  const details = buildDetails(run, loaded(summary));
  expect(details.owner).toBe(summary.owner);
  expect(details.stateMessage).toBeNull();
  // Raw-capture warning first, then the diagnosis' own.
  expect(details.warnings).toEqual([
    {
      severity: "warn",
      title: "history.raw_capture_missing_title",
      detail: "history.raw_capture_missing_detail",
    },
    { severity: "warn", title: "history.warning.speed_gap", detail: "Gap" },
  ]);
  // The run ID, times and size once, in the footer.
  expect(details.facts).toEqual([
    { label: "report.run_id", value: "run-001" },
    { label: "history.started", value: fmtTs(STARTED) },
    { label: "history.ended", value: fmtTs("2026-01-01T00:00:12Z") },
    { label: "history.summary_size", value: "72.3 s" },
    { label: "history.summary_sensor_count", value: "2" },
    { label: "history.raw_samples", value: "9,600" },
  ]);
  expect(details.reloadLabel).toBe("history.reload_insights");

  const findings = moreFindings(run, loaded(summary));
  expect(findings.primary).toEqual({
    source: "history.source.wheel_tire",
    signature: "T1 · 12.1 Hz @ 85 km/h",
    confidence:
      'history.confidence:{"level":"history.confidence_level.strong"}',
    tone: "success",
    location: "location.front_right_wheel",
    speedBand: "63–105 km/h",
    alsoAt: null,
    evidence: "Front-right wheel imbalance",
  });
  expect(findings.visibleSecondary).toHaveLength(2);
  expect(findings.hiddenSecondary).toHaveLength(1);
  const heatmap = buildDetails(run, loaded(summary)).more?.heatmap;
  expect(
    heatmap?.zones.find((zone) => zone.key === "front_right_wheel"),
  ).toMatchObject({
    // Translated from the location code, not the server's English label.
    label: "location.front_right_wheel",
    valueLabel: "32.0 dB",
    strongest: true,
  });
  expect(heatmap?.extras).toEqual(["custom bracket · 21.1 dB"]);
});

test("a near tie's location names both corners in the UI language", () => {
  const run = historyListRun("run-001", "missing");
  const summary = populatedInsights("run-001");
  summary.findings[1] = {
    ...summary.findings[1],
    suspected_source: "wheel/tire",
    // The server stores its English display text as the tie's location.
    strongest_location:
      "ambiguous location: Front Left Wheel / Front Right Wheel",
    location_hotspot: {
      top_location: "Front Left Wheel",
      ambiguous_location: true,
      ambiguous_locations: ["Front Left Wheel", "Front Right Wheel"],
    },
  };

  expect(moreFindings(run, loaded(summary)).visibleSecondary[0]).toMatchObject({
    source: "history.source.wheel_tire",
    location: "location.front_left_wheel / location.front_right_wheel",
  });
});

test("a run without a fault, or without enough evidence, is titled by its result alone", () => {
  const run = historyListRun("run-005");
  const title = (owner: Partial<HistoryInsightsPayload["owner"]>) => {
    const summary = populatedInsights("run-005");
    summary.owner = makeOwnerPage(owner);
    return buildRow(run, loaded(summary), false).title;
  };
  const noFault = {
    verdict: "no_fault",
    level: null,
    level_word: null,
  } as const;
  expect(title({ ...noFault, result: "No significant vibration" })).toBe(
    `${TITLE_TIME} · No significant vibration`,
  );
  expect(title({ ...noFault, result: "No result" })).toBe(
    `${TITLE_TIME} · No result`,
  );
  // The level is a fault's: a weak candidate is just not conclusive.
  expect(
    title({
      verdict: "weak_evidence",
      result: "Not conclusive",
      level: "weak",
      level_word: "Weak",
    }),
  ).toBe(`${TITLE_TIME} · Not conclusive`);
  expect(
    title({ level: "strong", level_word: "Strong", result: "Rear wheels" }),
  ).toBe(`${TITLE_TIME} · Rear wheels · Strong`);
});

test("a run started before the Pi clock was set shows no wall times", () => {
  const run = { ...historyListRun("run-clock"), start_time_unverified: true };
  const detail = loaded(populatedInsights("run-clock"));
  expect(buildRow(run, detail, false).title).toBe(
    "history.date_unknown · Front-left wheel · Moderate",
  );
  const facts = buildDetails(run, detail).facts;
  expect(facts[1]).toEqual({
    label: "history.started",
    value: "history.time_unknown",
  });
  expect(facts[2]).toEqual({
    label: "history.ended",
    value: "history.time_unknown",
  });
});

test("a run cut off before Stop says so in its row", () => {
  const run = historyListRun("run-cut");
  const detail = loaded(populatedInsights("run-cut"));
  expect(buildRow(run, detail, false).chips).toEqual([]);
  expect(buildRow({ ...run, interrupted: true }, detail, false).chips).toEqual([
    { key: "interrupted", text: "history.interrupted", tone: "warn" },
  ]);
});

test("a closed run keeps its loaded title; only a first load or a failure says so", () => {
  const run = historyListRun("run-002");
  const summary = populatedInsights("run-002");
  // Reloading (a language switch) keeps the title until the new one arrives.
  const reloading = { ...loaded(summary), loading: true };
  expect(buildRow(run, reloading, false).title).toBe(
    `${TITLE_TIME} · Front-left wheel · Moderate`,
  );

  const first = { ...EMPTY_RUN_DETAIL, loading: true, pdfLoading: true };
  const row = buildRow(run, first, true);
  expect(row.title).toBe(`${TITLE_TIME} · history.row_summary_loading`);
  expect(row.subtitle).toBe("Track Car · 0:12");
  expect(row.pdfLabel).toBe("history.generating_pdf");
  expect(row.pdfLoading).toBe(true);
  const details = buildDetails(run, first);
  expect(details.owner).toBeNull();
  expect(details.more).toBeNull();
  expect(details.stateMessage).toBe("history.loading_insights");
  expect(details.reloadDisabled).toBe(true);

  const failedLoad = { ...EMPTY_RUN_DETAIL, error: "history.error.insights" };
  expect(buildRow(run, failedLoad, false).title).toBe(
    `${TITLE_TIME} · history.row_status.unavailable`,
  );
  const failedDetails = buildDetails(run, failedLoad);
  expect(failedDetails.error).toBe("history.error.insights");
  expect(failedDetails.stateMessage).toBe("history.diagnosis_unavailable");
  expect(failedDetails.reloadLabel).toBe("history.load_insights");
});

test("a run still recording, analysing or failed says so in its title; the PDF waits", () => {
  const lifecycle = (
    stage: NonNullable<HistoryEntry["lifecycle"]>["stage"],
    state: "pending" | "degraded",
  ) => ({
    stage,
    raw_capture: "not_recorded" as const,
    post_analysis: state,
    report: state,
  });
  const analyzing: HistoryEntry = {
    ...historyListRun("run-003"),
    status: "analyzing",
    lifecycle: lifecycle("post_analysis_pending", "pending"),
  };
  const row = buildRow(analyzing, EMPTY_RUN_DETAIL, false);
  expect(row.title).toBe(`${TITLE_TIME} · history.row_status.analyzing`);
  expect(row.reportPendingHint).toBe("history.quick_report_pending");
  expect(buildDetails(analyzing, EMPTY_RUN_DETAIL).stateMessage).toBe(
    "history.findings_pending",
  );

  const recording: HistoryEntry = {
    ...analyzing,
    status: "recording",
    lifecycle: lifecycle("recording", "pending"),
  };
  expect(buildRow(recording, EMPTY_RUN_DETAIL, false).title).toBe(
    `${TITLE_TIME} · history.row_status.recording`,
  );

  const degraded: HistoryEntry = {
    ...historyListRun("run-003b"),
    error_message: "analysis crashed",
    lifecycle: lifecycle("post_analysis_degraded", "degraded"),
  };
  const degradedRow = buildRow(degraded, EMPTY_RUN_DETAIL, false);
  expect(degradedRow.title).toBe(`${TITLE_TIME} · history.row_status.error`);
  expect(degradedRow.chips).toEqual([
    { key: "error-message", text: "analysis crashed", tone: "muted" },
  ]);
  expect(degradedRow.reportPendingHint).toBe("history.quick_report_pending");
});

test("explains degraded raw capture", () => {
  const run = historyListRun("run-004", "degraded");
  run.raw_capture_finalize = {
    status: "timeout",
    queue_depth: 3,
    error_summary: "raw capture finalize timed out",
  };
  const details = buildDetails(run, loaded(populatedInsights("run-004")));
  expect(details.warnings[0]).toEqual({
    severity: "warn",
    title: "history.raw_capture_degraded_title",
    detail:
      'history.raw_capture_degraded_timeout_detail:{"queueDepth":3,"errorSummary":"raw capture finalize timed out"}',
  });
});

test("a degraded raw capture without a queue depth says so in Dutch", async () => {
  await useCatalog("nl");
  const run = historyListRun("run-005", "degraded");
  run.raw_capture_finalize = { status: "enqueue_timeout" };
  const details = buildDetails(run, loaded(populatedInsights("run-005")));
  expect(details.warnings[0]?.detail).toBe(
    "De ruwe-opnamefinalisatie kon niet meer in de wachtrij worden gezet voordat stoppen was voltooid. Wachtrijdiepte bij falen: niet gemeld. Fout: niet gemeld.",
  );
});

test("the same wheel's twice-per-turn order is part of the diagnosed finding, not another candidate", () => {
  const summary = populatedInsights("run-014");
  summary.diagnosis = makeDiagnosis({
    ...summary.diagnosis,
    order_findings: [
      {
        finding_id: "finding-1",
        source: "wheel/tire",
        order_code: "T1",
        location: "Front Right Wheel",
        confidence_level: "strong",
        frequency_hz: 12.1,
        phases: [],
        presence_ratio: 1,
        reference_speed_kmh: 85,
        speed_min_kmh: 63,
        speed_max_kmh: 105,
      },
      {
        finding_id: "finding-5",
        source: "wheel/tire",
        order_code: "T2",
        location: "Front Right Wheel",
        confidence_level: "moderate",
        frequency_hz: 24.2,
        phases: [],
        presence_ratio: 1,
        reference_speed_kmh: 85,
        speed_min_kmh: 63,
        speed_max_kmh: 105,
      },
      {
        finding_id: "finding-2",
        source: "driveline",
        order_code: "P1",
        location: "Driveshaft Tunnel",
        confidence_level: "moderate",
        frequency_hz: 18.5,
        phases: [],
        presence_ratio: 1,
        reference_speed_kmh: 85,
        speed_min_kmh: 63,
        speed_max_kmh: 105,
      },
    ],
  });
  summary.findings = [
    summary.findings[0],
    makeHistoryFinding({
      finding_id: "finding-5",
      frequency_hz_or_order: "2x wheel",
      evidence_summary: "The same wheel at twice per turn",
    }),
    ...summary.findings.slice(1),
  ];
  const findings = moreFindings(historyListRun("run-014"), loaded(summary));
  expect(findings.primary?.alsoAt).toBe(
    'history.also_at:{"orders":"T2 (24.2 Hz)"}',
  );
  // The driveline order elsewhere stays a candidate of its own.
  expect(
    [...findings.visibleSecondary, ...findings.hiddenSecondary].map(
      (finding) => finding.evidence,
    ),
  ).toEqual([
    "Secondary driveline contribution",
    "Engine harmonics remain visible",
    "Cabin resonance remains possible",
  ]);
});

test("an EV motor fault is named for the motor, not the driveline", () => {
  const summary = populatedInsights("run-010");
  Object.assign(summary.diagnosis, { source: "driveline", order_code: "P1" });
  summary.diagnosis.conditions.fuel_type = "EV";
  const findings = moreFindings(historyListRun("run-010"), loaded(summary));
  expect(findings.primary?.source).toBe("history.source.motor");
});

test("an engine order on the propshaft's rhythm without measured RPM names both causes", () => {
  const summary = populatedInsights("run-010");
  Object.assign(summary.diagnosis, {
    source: "engine",
    order_code: "E3",
    frequency_hz: null,
    alternative: { source: "driveline", order_code: "P2" },
  });
  const findings = moreFindings(historyListRun("run-010"), loaded(summary));
  expect(findings.primary).toMatchObject({
    source:
      'history.source_or:{"source":"history.source.engine","other":"history.source.driveline"}',
    signature: "E3 / P2",
  });
});

test("shows every History speed in the m/s setting", () => {
  speedUnit.value = "mps";
  const findings = moreFindings(
    historyListRun("run-007"),
    loaded(populatedInsights("run-007")),
  );
  expect(findings.primary).toMatchObject({
    signature: "T1 · 12.1 Hz @ 24 m/s",
    speedBand: "18–29 m/s",
  });
  expect(
    [...findings.visibleSecondary, ...findings.hiddenSecondary].map(
      (finding) => finding.speedBand,
    ),
  ).toEqual(["17–22 m/s", "idle", "28–33 m/s"]);
});

test("relabels the analysis speed bands in the display unit", () => {
  expect(speedBandLabel("80-100 km/h")).toBe("80–100 km/h");
  speedUnit.value = "mps";
  expect(speedBandLabel("72-108 km/h")).toBe("20–30 m/s");
  expect(speedBandLabel("90 km/h")).toBe("25 m/s");
  expect(speedBandLabel(" 36.0-54.0 km/h ")).toBe("10–15 m/s");
  // Labels in another shape are shown as the server wrote them.
  expect(speedBandLabel("idle")).toBe("idle");
  expect(speedBandLabel("80-100 mph")).toBe("80-100 mph");
});

test("labels sources, folding unknown keys into title case", () => {
  // Backend source values (VibrationSource) use "wheel/tire" and "body resonance".
  expect(sourceLabel("wheel/tire")).toBe("history.source.wheel_tire");
  expect(sourceLabel("body resonance")).toBe("history.source.body_resonance");
  expect(sourceLabel("rear_axle-hub")).toBe("Rear Axle Hub");
  expect(sourceLabel("Custom Thing")).toBe("Custom Thing");
  expect(sourceLabel("")).toBe("report.missing");
});

test("places heatmap rows by location code and scales the colour", () => {
  expect(normalizeUnit(5, 0, 10)).toBe(0.5);
  expect(normalizeUnit(15, 10, 20)).toBe(0.5);
  expect(normalizeUnit(7, 7, 7)).toBe(0.5);
  expect(normalizeUnit(0, 0, 0)).toBe(0);
  expect(heatColor(0)).toBe("hsl(212 76% 48%)");
  expect(heatColor(1)).toBe("hsl(22 76% 48%)");
  const single = buildHeatmap(
    makeHistoryInsightsPayload({
      sensor_intensity_by_location: [
        makeLocationIntensityRow({
          location: "Trunk",
          location_code: "trunk",
          p95_intensity_db: 10,
        }),
      ],
    }),
  );
  expect(single.zones.find((zone) => zone.key === "trunk")).toMatchObject({
    label: "location.trunk",
    strongest: true,
    accent: { fillPercent: 50 },
  });
});

test("heatmap says 'no sensor' where none was assigned, 'missing' where one sent nothing", () => {
  const heatmap = buildHeatmap(
    makeHistoryInsightsPayload({
      metadata: {
        sensor_snapshots: [
          { sensor_id: "a", location_code: "front_left_wheel" },
          { sensor_id: "b", location_code: "rear_right_wheel" },
        ],
      },
      sensor_intensity_by_location: [
        makeLocationIntensityRow({
          location: "Front Left Wheel",
          location_code: "front_left_wheel",
          p95_intensity_db: 7.5,
        }),
      ],
    }),
  );
  const value = (key: string) =>
    heatmap.zones.find((zone) => zone.key === key)?.valueLabel;
  expect(value("front_left_wheel")).toBe("7.5 dB");
  expect(value("rear_right_wheel")).toBe("report.missing");
  expect(value("engine_bay")).toBe("history.heatmap_no_sensor");
  expect(value("trunk")).toBe("history.heatmap_no_sensor");
});
