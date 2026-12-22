import type { ComponentChildren } from "preact";

import { t } from "../i18n";
import { Disclosure } from "./disclosure";

/** Building blocks shared by the maintenance pages (ESP flash, update, internet). */

export type Variant = "bad" | "muted" | "ok" | "warn";

export interface Badge {
  text: string;
  variant: Variant;
}

export interface StatusRow {
  label: string;
  value: string;
}

/** Rows from (catalog key, value) pairs; a pair without a value is left out. */
export function statusRows(
  pairs: ReadonlyArray<
    readonly [labelKey: string, value: string | null | undefined | false]
  >,
): StatusRow[] {
  return pairs.flatMap(([labelKey, value]) =>
    typeof value === "string" ? [{ label: t(labelKey), value }] : [],
  );
}

export interface ReadinessItem {
  label: string;
  detail: string;
  state: "attention" | "blocked" | "ready";
}

export interface Readiness {
  title: string;
  summary: string;
  stateLabel: string;
  stateVariant: Variant;
  items: readonly ReadinessItem[];
}

export interface Stage {
  phase: string;
  state: "active" | "attention" | "done" | "upcoming";
  title: string;
  detail: string;
}

/** A job on the Pi; its texts are `settings.<family>.*` in the catalog. */
type JobFamily = "update" | "esp_flash";

const JOB_STATE_VARIANTS: Record<string, Variant> = {
  failed: "bad",
  running: "warn",
  success: "ok",
};

export function jobBadge(state: string): Badge {
  return {
    text: t(`maintenance.state.${state}`),
    variant: JOB_STATE_VARIANTS[state] ?? "muted",
  };
}

/** A phase in words; one the catalog does not know shows as the server names it. */
export function phaseLabel(family: JobFamily, phase: string): string {
  const key = `settings.${family}.phase.${phase}`;
  const text = t(key);
  return text === key ? phase : text;
}

/** What to do about a job that stopped early; *guidance* names the advice. */
export function recoveryGuidance(family: JobFamily, guidance: string) {
  const key = `settings.${family}.recovery.${guidance}`;
  return { title: t(`${key}.title`), detail: t(`${key}.detail`) };
}

/** Shown in place of the start checklist after a job stopped early. */
export function recoveryReadiness(
  family: JobFamily,
  job: {
    state: string;
    failedStep: string;
    capturedDetail: string;
    guidance: string;
    /** Something must be put right before a retry can work. */
    blocked: boolean;
  },
): Readiness {
  const key = `settings.${family}.recovery`;
  const { title, detail } = recoveryGuidance(family, job.guidance);
  return {
    title: t("maintenance.recovery.title"),
    summary: t(`${key}.summary_${job.blocked ? "blocked" : "retry"}`),
    stateLabel: job.blocked
      ? t("maintenance.readiness.blocked")
      : jobBadge(job.state).text,
    stateVariant: "bad",
    items: [
      {
        label: t("maintenance.recovery.failed_step"),
        detail: job.failedStep,
        state: "attention",
      },
      {
        label: t("maintenance.recovery.captured_detail"),
        detail: job.capturedDetail,
        state: "attention",
      },
      {
        label: t("maintenance.recovery.next_step"),
        detail: job.blocked
          ? t(`${key}.next_step_blocked`)
          : `${title} — ${detail}`,
        state: job.blocked ? "blocked" : "attention",
      },
    ],
  };
}

/** What the log card says while a job in *state* has no log lines. */
export function emptyLogText(
  family: JobFamily,
  state: string,
): { title: string; body: string } {
  const kind =
    state === "running"
      ? "running"
      : state === "idle" || state === "success"
        ? "idle"
        : "failed";
  return {
    title: t(`settings.${family}.log_${kind}_title`),
    body: t(`settings.${family}.log_${kind}_body`),
  };
}

/**
 * The stages of a job of *family* that is (or stopped) at phase *current*:
 * done before it, upcoming after it. A `state` other than idle, running or
 * success stopped the job.
 */
export function jobStages(
  family: JobFamily,
  phases: readonly string[],
  state: string,
  current: string | null,
): Stage[] {
  const reached = current === null ? -1 : phases.indexOf(current);
  return phases.map((phase, index) => {
    let stage: Stage["state"] = "upcoming";
    if (state === "success" || (state !== "idle" && index < reached)) {
      stage = "done";
    } else if (state !== "idle" && index === reached) {
      stage = state === "running" ? "active" : "attention";
    }
    return {
      phase,
      state: stage,
      title: phaseLabel(family, phase),
      detail: t(`settings.${family}.journey.detail.${phase}`),
    };
  });
}

export function Pill(props: {
  id?: string;
  variant: Variant;
  children: ComponentChildren;
}) {
  return (
    <span id={props.id} class="pill" data-variant={props.variant}>
      {props.children}
    </span>
  );
}

export function StatusGrid(props: { rows: readonly StatusRow[] }) {
  return (
    <div class="status-grid">
      {props.rows.map((row) => (
        <div class="status-grid__row" key={`${row.label}:${row.value}`}>
          <span class="status-grid__label">{row.label}</span>
          <span>{row.value}</span>
        </div>
      ))}
    </div>
  );
}

export function Note(props: { bad?: boolean; children: ComponentChildren }) {
  return (
    <div
      class={
        props.bad
          ? "maintenance-note maintenance-note--bad"
          : "maintenance-note"
      }
    >
      {props.children}
    </div>
  );
}

export function InlineEmpty(props: { title: string; body: string }) {
  return (
    <div class="empty-state empty-state--inline">
      <strong class="empty-state__title">{props.title}</strong>
      <span class="empty-state__body">{props.body}</span>
    </div>
  );
}

export function Card(props: {
  title: string;
  subtitle?: string;
  badge?: ComponentChildren;
  hero?: boolean;
  children: ComponentChildren;
}) {
  return (
    <section
      class={
        props.hero
          ? "maintenance-card maintenance-card--hero"
          : "maintenance-card"
      }
    >
      <div class="maintenance-card__header">
        <div>
          <div class="maintenance-card__title">{props.title}</div>
          {props.subtitle ? <div class="subtle">{props.subtitle}</div> : null}
        </div>
        {props.badge}
      </div>
      {props.children}
    </section>
  );
}

export function ReadinessPanel(props: { model: Readiness }) {
  const { model } = props;
  return (
    <section class="maintenance-readiness">
      <div class="maintenance-readiness__header">
        <div class="maintenance-readiness__heading">
          <div class="maintenance-readiness__title">{model.title}</div>
          <div class="maintenance-readiness__summary">{model.summary}</div>
        </div>
        <Pill variant={model.stateVariant}>{model.stateLabel}</Pill>
      </div>
      <ul class="maintenance-readiness__list">
        {model.items.map((item, index) => (
          <li
            key={`${item.label}:${index}`}
            class="maintenance-readiness__item"
            data-readiness-state={item.state}
          >
            <span aria-hidden="true" class="maintenance-readiness__marker">
              {item.state === "ready" ? "✓" : "!"}
            </span>
            <div class="maintenance-readiness__body">
              <div class="maintenance-readiness__label">{item.label}</div>
              <div class="maintenance-readiness__detail">{item.detail}</div>
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}

/**
 * The stages of a maintenance job. Before a job starts every stage is upcoming
 * and the list only explains what will happen, so it folds away; once a job
 * runs it shows as live progress.
 */
export function StageList(props: { stages: readonly Stage[] }) {
  const list = (
    <ol class="maintenance-stage-list">
      {props.stages.map((stage, index) => (
        <li
          key={stage.phase}
          class="maintenance-stage"
          data-stage-phase={stage.phase}
          data-stage-state={stage.state}
          aria-current={stage.state === "active" ? "step" : undefined}
        >
          <span class="maintenance-stage__marker">
            {stage.state === "done" ? "✓" : `${index + 1}`}
          </span>
          <div class="maintenance-stage__body">
            <div class="maintenance-stage__title">{stage.title}</div>
            <div class="maintenance-stage__detail">{stage.detail}</div>
          </div>
          <span class="maintenance-stage__state">
            {t(`maintenance.stage_state.${stage.state}`)}
          </span>
        </li>
      ))}
    </ol>
  );
  if (!props.stages.every((stage) => stage.state === "upcoming")) {
    return list;
  }
  return (
    <Disclosure
      look="inline"
      class="maintenance-stage-explainer"
      title={t("maintenance.stages_idle_summary")}
    >
      {list}
    </Disclosure>
  );
}

/** Start, or Cancel while the job runs. */
export function JobButtons(props: {
  startId: string;
  cancelId: string;
  running: boolean;
  canStart: boolean;
  startLabel: string;
  cancelLabel: string;
  onStart: () => Promise<void>;
  onCancel: () => Promise<void>;
}) {
  const { running } = props;
  return (
    <div class="maintenance-action-row">
      <button
        type="button"
        id={props.startId}
        class="btn btn--success"
        hidden={running}
        disabled={!props.canStart}
        onClick={() => void props.onStart()}
      >
        {props.startLabel}
      </button>
      <button
        type="button"
        id={props.cancelId}
        class="btn btn--danger"
        hidden={!running}
        disabled={!running}
        onClick={() => void props.onCancel()}
      >
        {props.cancelLabel}
      </button>
    </div>
  );
}
