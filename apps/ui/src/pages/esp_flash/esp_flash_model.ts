import type {
  EspFlashHistoryAttemptPayload,
  EspFlashLogsPayload,
  EspFlashStatusPayload,
  EspSerialPortPayload,
} from "../../api/types";
import {
  type Badge,
  jobBadge,
  jobStages,
  phaseLabel,
  type Readiness,
  recoveryReadiness,
  type Stage,
  type StatusRow,
  statusRows,
} from "../../components/maintenance";
import { formatEpochTimestamp } from "../../format";
import { t } from "../../i18n";

/** Pure text and state derivations for the ESP flash page. */

export const AUTO_PORT = "__auto__";
const JOURNEY_PHASES = [
  "validating",
  "preparing",
  "erasing",
  "flashing",
  "done",
];

export interface FlashView {
  status: EspFlashStatusPayload;
  ports: readonly EspSerialPortPayload[];
  selectedPort: string;
  attempts: readonly EspFlashHistoryAttemptPayload[];
  /** The step the job is at, or stopped at (see `nextJourneyPhase`). */
  journeyPhase: string | null;
}

interface AttemptItem {
  badge: Badge;
  port: string;
  meta: string;
  error: string | null;
}

function isJourneyPhase(phase: string): boolean {
  return JOURNEY_PHASES.includes(phase);
}

function stopped(state: string): boolean {
  return state === "failed" || state === "cancelled";
}

/**
 * Remembers the last journey step so a later status that only says "failed"
 * still points at the step that failed.
 */
export function nextJourneyPhase(
  previous: string | null,
  status: EspFlashStatusPayload,
): string | null {
  if (isJourneyPhase(status.phase)) {
    return status.phase;
  }
  return stopped(status.state) || status.state === "running" ? previous : null;
}

export function portLabel(port: EspSerialPortPayload): string {
  return port.description ? `${port.port} — ${port.description}` : port.port;
}

function targetLabel(view: FlashView): string {
  const picked = view.selectedPort !== AUTO_PORT ? view.selectedPort : null;
  return (
    view.status.selected_port || picked || t("settings.esp_flash.auto_detect")
  );
}

function detectedPortsLabel(view: FlashView): string {
  if (view.ports.length === 0) {
    return t("settings.esp_flash.readiness.no_ports");
  }
  if (view.ports.length === 1) {
    return t("settings.esp_flash.readiness.one_port", {
      port: portLabel(view.ports[0]),
    });
  }
  return t("settings.esp_flash.readiness.multiple_ports", {
    count: view.ports.length,
  });
}

export function statusBadge({ status: { state, error } }: FlashView): Badge {
  const badge = jobBadge(state);
  return error ? { ...badge, text: `${badge.text} — ${error}` } : badge;
}

export function canStart(view: FlashView): boolean {
  return view.status.state !== "running" && view.ports.length > 0;
}

export function startLabel(view: FlashView): string {
  return t(
    stopped(view.status.state)
      ? "settings.esp_flash.retry"
      : "settings.esp_flash.start",
  );
}

/** Which `settings.esp_flash.recovery` advice fits a job that stopped at *phase*. */
function recoveryAdvice(state: string, phase: string): string {
  if (state === "cancelled") {
    return "cancelled";
  }
  return isJourneyPhase(phase) && phase !== "done" ? phase : "generic";
}

/** The start (or, after a failure, recovery) checklist above the buttons. */
export function startReadiness(view: FlashView): Readiness {
  const state = view.status.state;
  const portsDetected = view.ports.length > 0;
  if (stopped(state)) {
    const phase = view.journeyPhase ?? view.status.phase;
    return recoveryReadiness("esp_flash", {
      state,
      failedStep: phaseLabel("esp_flash", phase),
      capturedDetail:
        view.status.error || t("settings.esp_flash.recovery.fallback_error"),
      guidance: recoveryAdvice(state, phase),
      blocked: !portsDetected,
    });
  }
  const running = state === "running";
  const readiness = portsDetected ? "ready" : "blocked";
  return {
    title: t("maintenance.readiness.title"),
    summary: t(
      `settings.esp_flash.start_readiness.summary_${running ? "running" : readiness}`,
    ),
    stateLabel: t(`maintenance.readiness.${running ? "running" : readiness}`),
    stateVariant: running ? "warn" : portsDetected ? "ok" : "bad",
    items: [
      {
        label: t("settings.esp_flash.start_readiness.item.connection"),
        detail: portsDetected
          ? t("settings.esp_flash.start_readiness.item.connection_ready", {
              ports: detectedPortsLabel(view),
            })
          : t("settings.esp_flash.start_readiness.item.connection_blocked"),
        state: readiness,
      },
      {
        label: t("settings.esp_flash.start_readiness.item.target"),
        detail: portsDetected
          ? t("settings.esp_flash.start_readiness.item.target_ready", {
              target: targetLabel(view),
            })
          : t("settings.esp_flash.start_readiness.item.target_blocked"),
        state: readiness,
      },
    ],
  };
}

type Attempt = Pick<
  EspFlashStatusPayload,
  | "auto_detect"
  | "error"
  | "exit_code"
  | "finished_at"
  | "selected_port"
  | "started_at"
  | "state"
>;

/** API history, or the finished status itself when the history is empty. */
function attempts({ attempts, status }: FlashView): readonly Attempt[] {
  if (
    attempts.length > 0 ||
    status.state === "idle" ||
    status.state === "running"
  ) {
    return attempts;
  }
  return [status];
}

export function readinessSummary(view: FlashView): string {
  const state = view.status.state;
  if (state === "running" || state === "success" || stopped(state)) {
    return t(`settings.esp_flash.readiness.summary.${state}`);
  }
  return t(
    view.ports.length > 0
      ? "settings.esp_flash.readiness.summary.ready_ports"
      : "settings.esp_flash.readiness.summary.ready_no_ports",
  );
}

export function readinessRows(view: FlashView): StatusRow[] {
  const { status } = view;
  const latest = attempts(view)[0];
  return statusRows([
    ["settings.esp_flash.readiness.detected_ports", detectedPortsLabel(view)],
    ["settings.esp_flash.readiness.selected_target", targetLabel(view)],
    [
      "settings.esp_flash.readiness.current_step",
      status.state === "running" && phaseLabel("esp_flash", status.phase),
    ],
    [
      "settings.esp_flash.readiness.last_success",
      status.last_success_at != null &&
        formatEpochTimestamp(status.last_success_at),
    ],
    [
      "settings.esp_flash.readiness.last_result",
      latest &&
        t("settings.esp_flash.last_result_value", {
          state: jobBadge(latest.state).text,
          when: formatEpochTimestamp(latest.finished_at ?? latest.started_at),
        }),
    ],
  ]);
}

export function journeyStages(view: FlashView): Stage[] {
  return jobStages(
    "esp_flash",
    JOURNEY_PHASES,
    view.status.state,
    view.journeyPhase,
  );
}

export function journeyNote(view: FlashView): string | null {
  const state = view.status.state;
  return stopped(state)
    ? t(`settings.esp_flash.journey_terminal.${state}`)
    : null;
}

export function historyItems(view: FlashView): AttemptItem[] {
  return attempts(view)
    .slice(0, 5)
    .map((attempt) => {
      const meta = [
        attempt.finished_at != null
          ? t("settings.esp_flash.history_finished_at", {
              value: formatEpochTimestamp(attempt.finished_at),
            })
          : t("settings.esp_flash.history_started_at", {
              value: formatEpochTimestamp(attempt.started_at),
            }),
        t(
          attempt.auto_detect
            ? "settings.esp_flash.history_auto_detect_used"
            : "settings.esp_flash.history_manual_target_used",
        ),
      ];
      if (attempt.exit_code != null) {
        meta.push(
          t("settings.esp_flash.history_exit_code", {
            code: attempt.exit_code,
          }),
        );
      }
      return {
        badge: jobBadge(attempt.state),
        port: attempt.selected_port || t("settings.esp_flash.auto_detect"),
        meta: meta.join(" · "),
        error: attempt.error ?? null,
      };
    });
}

/** The flash log fetched so far: whose job it is, its text, and the next line to ask for. */
export interface FlashLog {
  jobId: number | null;
  text: string;
  next: number;
}

export const EMPTY_FLASH_LOG: FlashLog = { jobId: null, text: "", next: 0 };

/**
 * The log to continue from for *status*'s job, with *page* appended when given.
 * A new job (or a cleared log) starts again at line 0: the server numbers each
 * job's lines from 0.
 */
export function continueFlashLog(
  log: FlashLog,
  status: EspFlashStatusPayload,
  page?: EspFlashLogsPayload,
): FlashLog {
  const current =
    status.log_count === 0 || (status.job_id ?? null) !== log.jobId
      ? { jobId: status.job_id ?? null, text: "", next: 0 }
      : log;
  if (page === undefined) return current;
  return {
    jobId: current.jobId,
    text:
      page.lines.length > 0
        ? `${current.text}${page.lines.join("\n")}\n`
        : current.text,
    next: page.next_index,
  };
}
