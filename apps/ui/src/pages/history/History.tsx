import type { CSSProperties, TargetedMouseEvent } from "preact";

import { historyExportUrl } from "../../api/history";
import type { HistoryEntry, HistoryInsightsPayload } from "../../api/types";
import { navigate } from "../../app_store";
import { t } from "../../i18n";
import {
  buildHeatmap,
  diagnosedFinding,
  EMPTY_RUN_DETAIL,
  type Finding,
  failed,
  otherFindings,
  postAnalysisReady,
  type RunDetail,
  reportReady,
  runFacts,
  runSubtitle,
  runTitle,
  runWarnings,
} from "./history_model";
import {
  deleteAllInFlight,
  deleteAllRuns,
  deleteRun,
  details,
  downloadReport,
  expandedRunId,
  listError,
  refreshHistory,
  reloadDiagnosis,
  runs,
  toggleRun,
} from "./history_store";

type OwnerPage = HistoryInsightsPayload["owner"];
type ChecksPayload = HistoryInsightsPayload["checks"];

/** Other candidates listed before "show more". */
const VISIBLE_FINDINGS = 2;
/** Run buttons sit inside the run card; keep their clicks to themselves. */
function action(run: () => void) {
  return (event: TargetedMouseEvent<HTMLElement>) => {
    event.preventDefault();
    event.stopPropagation();
    run();
  };
}

function EmptyState() {
  return (
    <li class="empty-state empty-state--inline empty-state--actionable">
      <strong class="empty-state__title">{t("history.empty.title")}</strong>
      <span class="empty-state__body">{t("history.empty.body")}</span>
      <span class="empty-state__detail">{t("history.empty.detail")}</span>
      <div class="empty-state__actions">
        <button
          type="button"
          class="btn btn--primary"
          data-inline-state-action="open-live"
          onClick={() => navigate("dashboardView")}
        >
          {t("history.empty.action")}
        </button>
      </div>
    </li>
  );
}

function RunRow(props: {
  run: HistoryEntry;
  detail: RunDetail;
  title: string;
  isExpanded: boolean;
}) {
  const { run, detail, title, isExpanded } = props;
  const runId = run.run_id;
  const toggleTitle = t(
    isExpanded
      ? "history.close_diagnosis_for_run"
      : "history.open_diagnosis_for_run",
    { run: title },
  );
  const errorMessage = failed(run) ? run.error_message : null;
  return (
    <div
      class="history-row"
      data-expanded={isExpanded ? "true" : undefined}
      data-run-row="1"
      data-run={runId}
    >
      <button
        class="history-row__toggle"
        type="button"
        aria-expanded={isExpanded ? "true" : "false"}
        aria-label={toggleTitle}
        title={toggleTitle}
        data-run-toggle="details"
        data-run={runId}
        onClick={() => toggleRun(runId)}
      >
        <span class="history-row__toggle-icon" aria-hidden="true" />
        <span class="history-row__heading">
          <span class="history-row__title">{title}</span>
          <span class="history-row__subtitle">{runSubtitle(run, detail)}</span>
        </span>
      </button>
      <div class="history-row__actions">
        {reportReady(run) ? (
          <button
            class="btn btn--muted history-row__pdf"
            type="button"
            disabled={detail.pdfLoading}
            data-run-action="download-pdf"
            data-run={runId}
            onClick={action(() => void downloadReport(runId))}
          >
            {t(
              detail.pdfLoading
                ? "history.generating_pdf"
                : "history.generate_pdf",
            )}
          </button>
        ) : (
          <span class="history-row__action-hint">
            {t("history.quick_report_pending")}
          </span>
        )}
      </div>
      {run.interrupted || errorMessage ? (
        <div class="history-row__chips">
          {run.interrupted ? (
            <span class="history-row__chip history-row__chip--warn">
              {t("history.interrupted")}
            </span>
          ) : null}
          {errorMessage ? (
            <span class="history-row__chip history-row__chip--muted">
              {errorMessage}
            </span>
          ) : null}
        </div>
      ) : null}
      {detail.pdfError ? (
        <div class="history-inline-error history-row__error">
          {detail.pdfError}
        </div>
      ) : null}
    </div>
  );
}

/** Room beside the PDF's box for the wheel labels, drawn larger on screen. */
const DIAGRAM_SIDE_ROOM = 5;

/** The PDF's top-view car diagram, as the server lays it out: the suspected zone and each sensor's level. */
function CarDiagram(props: { diagram: OwnerPage["diagram"] }) {
  const { diagram } = props;
  return (
    <svg
      class="history-car"
      viewBox={`${-DIAGRAM_SIDE_ROOM} 0 ${diagram.width + 2 * DIAGRAM_SIDE_ROOM} ${diagram.height}`}
      role="img"
      aria-label={diagram.markers
        .map((marker) =>
          marker.value ? `${marker.label}: ${marker.value}` : marker.label,
        )
        .join(", ")}
    >
      <text
        class="history-car__front"
        x={diagram.width / 2}
        y={5.5}
        text-anchor="middle"
      >
        {diagram.front_label}
      </text>
      <rect
        class="history-car__body"
        x={diagram.body.x}
        y={diagram.body.y}
        width={diagram.body.width}
        height={diagram.body.height}
        rx={diagram.body_radius}
      />
      {diagram.windows.map((box, index) => (
        <rect
          key={`window:${index}`}
          class="history-car__window"
          x={box.x}
          y={box.y}
          width={box.width}
          height={box.height}
          rx={1.5}
        />
      ))}
      {diagram.zone ? (
        <rect
          class="history-car__zone"
          x={diagram.zone.x}
          y={diagram.zone.y}
          width={diagram.zone.width}
          height={diagram.zone.height}
          rx={2}
        />
      ) : null}
      {diagram.wheels.map((wheel) => (
        <rect
          key={wheel.code}
          class={
            wheel.highlighted
              ? "history-car__wheel history-car__wheel--highlighted"
              : "history-car__wheel"
          }
          data-wheel={wheel.code}
          x={wheel.x}
          y={wheel.y}
          width={wheel.width}
          height={wheel.height}
          rx={1.2}
        />
      ))}
      {diagram.markers.map((marker) =>
        marker.leader ? (
          <line
            key={`leader:${marker.code}`}
            class="history-car__leader"
            x1={marker.leader.x1}
            y1={marker.leader.y1}
            x2={marker.leader.x2}
            y2={marker.leader.y2}
          />
        ) : null,
      )}
      {diagram.markers.map((marker) => (
        <g
          key={marker.code}
          class={
            marker.strongest
              ? "history-car__marker history-car__marker--strongest"
              : marker.value
                ? "history-car__marker"
                : "history-car__marker history-car__marker--plain"
          }
          data-location-key={marker.code}
        >
          <circle cx={marker.cx} cy={marker.cy} r={marker.r} />
          {marker.text ? (
            <text
              x={marker.text.x}
              y={marker.text.y}
              text-anchor={marker.text.anchor}
              font-size={diagram.label_font_mm}
            >
              {marker.value}
            </text>
          ) : null}
        </g>
      ))}
    </svg>
  );
}

function StepBox(props: {
  title: string;
  body: string;
  fallback?: string | null;
  tone: "confirm" | "next";
}) {
  return (
    <div class={`history-owner__step history-owner__step--${props.tone}`}>
      <div class="history-owner__step-title">{props.title}</div>
      <strong class="history-owner__step-body">{props.body}</strong>
      {props.fallback ? (
        <p class="history-owner__step-fallback">{props.fallback}</p>
      ) : null}
    </div>
  );
}

/** One titled block of page 1; nothing when the server left it out. */
function OwnerSection(props: {
  title: string | null | undefined;
  /** A paragraph, or the lines of a list. */
  content: string | readonly string[] | null | undefined;
  numbered?: boolean;
}) {
  const { title, content } = props;
  if (!title || !content?.length) {
    return null;
  }
  const List = props.numbered ? "ol" : "ul";
  return (
    <section>
      <h4 class="history-owner__title">{title}</h4>
      {typeof content === "string" ? (
        <p class="history-owner__text">{content}</p>
      ) : (
        <List class="history-owner__list">
          {content.map((line) => (
            <li key={line}>{line}</li>
          ))}
        </List>
      )}
    </section>
  );
}

/** Page 1 of the PDF, as the server words it: the verdict, then what to do. */
function OwnerSummary(props: { owner: OwnerPage }) {
  const { owner } = props;
  return (
    <div class={`history-owner history-owner--${owner.tone}`}>
      <div class="history-owner__verdict">
        <h3 class="history-owner__headline">{owner.headline}</h3>
        {owner.level_word && owner.level_meaning ? (
          <div class="history-owner__confidence">
            <span class="history-owner__confidence-label">
              {owner.confidence_label}
            </span>
            <span class="history-owner__level">{owner.level_word}</span>
            <span>{owner.level_meaning}</span>
          </div>
        ) : null}
        <p class="history-owner__description">{owner.description}</p>
        {owner.candidate ? (
          <p class="history-owner__candidate">{owner.candidate}</p>
        ) : null}
      </div>
      <div class="history-owner__body">
        <CarDiagram diagram={owner.diagram} />
        <div class="history-owner__steps">
          <OwnerSection
            title={owner.reasons_title}
            content={owner.reasons}
            numbered
          />
          <OwnerSection title={owner.covered_title} content={owner.covered} />
          <OwnerSection
            title={owner.not_covered_title}
            content={owner.not_covered}
          />
          <OwnerSection title={owner.felt_title} content={owner.felt} />
          {owner.confirm_title && owner.confirm ? (
            <StepBox
              title={owner.confirm_title}
              body={owner.confirm}
              tone="confirm"
            />
          ) : null}
          {owner.recapture_title && owner.recapture.length ? (
            <OwnerSection
              title={owner.recapture_title}
              content={owner.recapture}
              numbered
            />
          ) : (
            <StepBox
              title={owner.next_step_title}
              body={owner.next_step}
              fallback={owner.fallback_step}
              tone="next"
            />
          )}
          <OwnerSection title={owner.verify_title} content={owner.verify} />
        </div>
      </div>
    </div>
  );
}

function FindingBody(props: { finding: Finding }) {
  const { finding } = props;
  return (
    <>
      <div class="history-finding-card__header">
        <strong class="history-finding-card__title">{finding.source}</strong>
        <span class="history-finding-card__signal">{finding.signature}</span>
        {finding.confidence ? (
          <span
            class={`history-finding-card__confidence history-finding-card__confidence--${finding.tone}`}
          >
            {finding.confidence}
          </span>
        ) : null}
      </div>
      <div class="history-finding-card__meta">
        {t("history.findings_location")}: <strong>{finding.location}</strong>
        {" · "}
        {t("history.findings_speed_band")}: <strong>{finding.speedBand}</strong>
      </div>
      {finding.alsoAt ? (
        <div class="history-finding-card__also">{finding.alsoAt}</div>
      ) : null}
      {finding.evidence ? (
        <p class="history-finding-card__summary">{finding.evidence}</p>
      ) : null}
    </>
  );
}

function FindingList(props: { findings: Finding[] }) {
  return (
    <ul class="history-findings-list">
      {props.findings.map((finding, index) => (
        <li
          key={index}
          class={`history-finding-card history-finding-card--${finding.tone}`}
        >
          <FindingBody finding={finding} />
        </li>
      ))}
    </ul>
  );
}

function CheckList(props: {
  title: string;
  lines: ChecksPayload["checked"];
  tone: string;
}) {
  const { title, lines, tone } = props;
  if (lines.length === 0) {
    return null;
  }
  return (
    <div class={`history-checks__group history-checks__group--${tone}`}>
      <div class="history-checks__title">{title}</div>
      <ul class="history-checks__list">
        {lines.map((line) => (
          <li key={line.label} class="history-checks__item">
            <strong>{line.label}</strong>: {line.value}
          </li>
        ))}
      </ul>
    </div>
  );
}

function Checks(props: { checks: ChecksPayload }) {
  const { checks } = props;
  return (
    <div class="history-checks">
      <CheckList
        title={checks.checked_title}
        lines={checks.checked}
        tone="checked"
      />
      <CheckList
        title={checks.not_checked_title}
        lines={checks.not_checked}
        tone="not-checked"
      />
      <CheckList
        title={checks.not_applicable_title}
        lines={checks.not_applicable}
        tone="not-applicable"
      />
      <CheckList
        title={checks.references_title}
        lines={checks.references}
        tone="references"
      />
    </div>
  );
}

/** The workshop view: the diagnosed finding with its harmonics, the other
 * candidates, and what the run could and couldn't check. */
function Findings(props: { summary: HistoryInsightsPayload }) {
  const { summary } = props;
  const diagnosed = diagnosedFinding(summary);
  const others = otherFindings(summary);
  const hidden = others.slice(VISIBLE_FINDINGS);
  return (
    <>
      {diagnosed ? (
        <div
          class={`history-finding-card history-finding-card--primary history-finding-card--${diagnosed.tone}`}
        >
          <FindingBody finding={diagnosed} />
        </div>
      ) : null}
      {others.length ? (
        <div class="history-secondary-findings">
          <div class="history-section-title">
            {t("history.secondary_candidates_title")}
          </div>
          <FindingList findings={others.slice(0, VISIBLE_FINDINGS)} />
          {hidden.length ? (
            <details class="history-secondary-findings__more">
              <summary>
                {t("history.show_more_findings", { count: hidden.length })}
              </summary>
              <FindingList findings={hidden} />
            </details>
          ) : null}
        </div>
      ) : null}
      <Checks checks={summary.checks} />
    </>
  );
}

function Heatmap(props: { summary: HistoryInsightsPayload }) {
  const heatmap = buildHeatmap(props.summary);
  return (
    <div class="history-heatmap">
      <div class="history-section-title">
        {t("history.preview_heatmap_title")}
      </div>
      <div class="history-heatmap__grid">
        {heatmap.zones.map((zone) => {
          const empty = zone.accent === null;
          const style: CSSProperties & Record<string, string> = {
            gridArea: zone.gridArea,
          };
          if (zone.accent) {
            style["--history-heatmap-accent"] = zone.accent.color;
            style["--history-heatmap-fill"] = `${zone.accent.fillPercent}%`;
          }
          return (
            <div
              key={zone.key}
              class={[
                "history-heatmap__zone",
                empty ? "history-heatmap__zone--empty" : "",
                !empty && zone.strongest
                  ? "history-heatmap__zone--strongest"
                  : "",
              ]
                .filter(Boolean)
                .join(" ")}
              style={style}
              title={empty ? zone.label : `${zone.label}: ${zone.valueLabel}`}
              data-location-key={zone.key}
            >
              <div class="history-heatmap__zone-label">{zone.label}</div>
              <div
                class={
                  empty
                    ? "history-heatmap__zone-value history-heatmap__zone-value--empty"
                    : "history-heatmap__zone-value"
                }
              >
                {zone.valueLabel}
              </div>
              <div class="history-heatmap__zone-meter" aria-hidden="true">
                {empty ? null : (
                  <span class="history-heatmap__zone-meter-fill" />
                )}
              </div>
            </div>
          );
        })}
      </div>
      {heatmap.extras.length ? (
        <div class="history-heatmap__extras">
          {heatmap.extras.map((extra, index) => (
            <div key={`${extra}:${index}`} class="history-heatmap__extra-chip">
              {extra}
            </div>
          ))}
        </div>
      ) : null}
    </div>
  );
}

function RunDetails(props: {
  run: HistoryEntry;
  detail: RunDetail;
  title: string;
}) {
  const { run, detail, title } = props;
  const { summary, loading } = detail;
  const runId = run.run_id;
  const warnings = runWarnings(run, summary);
  return (
    <div class="history-details-card">
      {summary ? (
        <OwnerSummary owner={summary.owner} />
      ) : (
        <div class="history-panel-state">
          {t(
            loading
              ? "history.loading_insights"
              : postAnalysisReady(run)
                ? "history.diagnosis_unavailable"
                : "history.findings_pending",
          )}
        </div>
      )}
      {detail.error ? (
        <div class="history-inline-error">{detail.error}</div>
      ) : null}
      {warnings.length ? (
        <div class="history-warning-list">
          {warnings.map((warning, index) => (
            <div
              key={index}
              class={`history-warning-banner history-warning-banner--${warning.severity}`}
            >
              <strong>{warning.title}</strong>
              {warning.detail ? (
                <div class="history-warning-banner__detail">
                  {warning.detail}
                </div>
              ) : null}
            </div>
          ))}
        </div>
      ) : null}
      {summary ? (
        <details class="history-more">
          <summary class="history-more__summary">
            {t("history.more_details")}
          </summary>
          <div class="history-more__body">
            <Findings summary={summary} />
            <Heatmap summary={summary} />
          </div>
        </details>
      ) : null}
      <div class="history-details-footer">
        <dl class="history-details-footer__facts">
          {runFacts(run, detail).map((fact) => (
            <div key={fact.label} class="history-details-footer__fact">
              <dt>{fact.label}</dt>
              <dd>{fact.value}</dd>
            </div>
          ))}
        </dl>
        <div class="history-details-footer__actions">
          <button
            class="btn btn--muted"
            type="button"
            disabled={loading}
            data-run-action="load-insights"
            data-run={runId}
            onClick={action(() => void reloadDiagnosis(runId))}
          >
            {t(
              loading
                ? "history.loading_insights"
                : summary
                  ? "history.reload_insights"
                  : "history.load_insights",
            )}
          </button>
          <a
            class="btn btn--muted"
            href={historyExportUrl(runId)}
            download={`${runId}.zip`}
            data-run-action="download-raw"
            data-run={runId}
            onClick={(event) => event.stopPropagation()}
          >
            {t("history.export")}
          </a>
          <button
            class="btn btn--danger-quiet"
            type="button"
            data-run-action="delete-run"
            data-run={runId}
            onClick={action(() => void deleteRun(runId, title))}
          >
            {t("history.delete")}
          </button>
        </div>
      </div>
    </div>
  );
}

export function History() {
  const list = runs.value;
  const expanded = expandedRunId.value;
  const detailById = details.value;
  const loadError = listError.value;
  return (
    <>
      <div class="history-toolbar">
        <div id="historySummary" class="history-toolbar__summary subtle">
          {list.length
            ? t("history.available_count", { count: list.length })
            : loadError === null
              ? t("history.none")
              : null}
        </div>
        <button
          id="refreshHistoryBtn"
          class="btn btn--muted history-toolbar__refresh"
          type="button"
          onClick={() => void refreshHistory()}
        >
          {t("history.refresh")}
        </button>
      </div>
      {loadError === null ? null : (
        <div id="historyListError" class="history-inline-error" role="alert">
          <strong>{t("history.load_failed")}</strong> {loadError}
        </div>
      )}
      <ol id="historyTableBody" class="history-list">
        {list.length === 0 ? (
          // A list that failed to load is not an empty one.
          loadError === null ? (
            <EmptyState />
          ) : null
        ) : (
          list.map((run) => {
            const detail = detailById[run.run_id] ?? EMPTY_RUN_DETAIL;
            const isExpanded = expanded === run.run_id;
            const title = runTitle(run, detail);
            return (
              <li
                key={run.run_id}
                class="history-list__item"
                data-expanded={isExpanded ? "true" : undefined}
              >
                <RunRow
                  run={run}
                  detail={detail}
                  title={title}
                  isExpanded={isExpanded}
                />
                {isExpanded ? (
                  <RunDetails run={run} detail={detail} title={title} />
                ) : null}
              </li>
            );
          })
        )}
      </ol>
      {list.length ? (
        <div class="history-list-footer">
          <button
            id="deleteAllRunsBtn"
            class="history-quiet-action"
            type="button"
            disabled={deleteAllInFlight.value}
            onClick={() => void deleteAllRuns()}
          >
            {t("history.delete_all")}
          </button>
        </div>
      ) : null}
    </>
  );
}
