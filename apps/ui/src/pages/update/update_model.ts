import type {
  HealthStatusPayload,
  UpdateIssue,
  UpdateStartRequestPayload,
  UpdateStatusPayload,
  UsbInternetStatusPayload,
} from "../../api/types";
import {
  type Badge,
  jobStages,
  type Readiness,
  type ReadinessItem,
  type Stage,
  type StatusRow,
  statusRows,
  type Variant,
} from "../../components/maintenance";
import { formatEpochTimestamp, formatInt } from "../../format";
import { t } from "../../i18n";

/** Pure text and state derivations for the System update page. */

export type Transport = UpdateStartRequestPayload["transport"];

export interface UpdateView {
  status: UpdateStatusPayload | null;
  health: HealthStatusPayload | null;
  internet: UsbInternetStatusPayload;
  /** The transport the user picked; the running job's transport wins. */
  transportChoice: Transport;
  ssid: string;
}

interface FailureSummary {
  phaseLabel: string;
  message: string | null;
  detail: string | null;
  recoveryTitle: string;
  recoveryDetail: string;
}

const STATE_VARIANTS: Record<UpdateStatusPayload["state"], Variant> = {
  idle: "muted",
  running: "warn",
  success: "ok",
  failed: "bad",
};
const ASSET_ISSUE_RE = /asset|artifacts|stale|hash|missing/i;
const WIFI_STAGES = [
  "validating",
  "stopping_hotspot",
  "connecting_wifi",
  "checking",
  "downloading",
  "installing",
  "restoring_hotspot",
  "done",
];
const USB_STAGES = [
  "validating",
  "connecting_usb_internet",
  "checking",
  "downloading",
  "installing",
  "done",
];
const RECOVERY_GUIDANCE: Record<string, string> = {
  stopping_hotspot: "wifi",
  connecting_wifi: "wifi",
  restoring_hotspot: "wifi",
  connecting_usb_internet: "usb",
  checking: "network",
  downloading: "network",
  installing: "install",
};
const HEALTH_VARIANTS: Record<HealthStatusPayload["status"], Variant> = {
  ok: "ok",
  warn: "warn",
  degraded: "warn",
};
const INTERNET_VARIANTS = {
  usable: "ok",
  detected: "warn",
  not_detected: "muted",
} as const;
const SUBSYSTEM_RANK = { ready: 0, degraded: 1, unhealthy: 2 } as const;

export function offlineInternetStatus(): UsbInternetStatusPayload {
  return {
    detected: false,
    usable: false,
    interface_name: null,
    connection_name: null,
    driver: null,
    ipv4_addresses: [],
    gateway: null,
    has_default_route: false,
    diagnostic: t("settings.internet.load_failed"),
  };
}

export function isRunning(view: UpdateView): boolean {
  return view.status?.state === "running";
}

export function activeTransport(view: UpdateView): Transport {
  if (view.status?.state === "running") {
    return view.status.transport;
  }
  return view.internet.usable && view.transportChoice === "usb_internet"
    ? "usb_internet"
    : "wifi";
}

export function formatDuration(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  if (hours > 0) {
    return `${hours}h ${minutes}m ${secs}s`;
  }
  return minutes > 0 ? `${minutes}m ${secs}s` : `${secs}s`;
}

/** An issue raised while the hotspot comes back calls that phase "restore". */
function normalizePhase(phase: string): string {
  return phase === "restore" ? "restoring_hotspot" : phase;
}

export function formatPhase(phase: string): string {
  const normalized = normalizePhase(phase);
  const key = `settings.update.phase.${normalized}`;
  const text = t(key);
  return text === key ? normalized : text;
}

/** The issue raised in the failed phase, else the most recent issue. */
function primaryIssue(status: UpdateStatusPayload): UpdateIssue | null {
  const latestFirst = [...status.issues].reverse();
  return (
    latestFirst.find((issue) => normalizePhase(issue.phase) === status.phase) ??
    latestFirst[0] ??
    null
  );
}

export function failureSummary(
  status: UpdateStatusPayload,
): FailureSummary | null {
  if (status.state !== "failed") {
    return null;
  }
  const issue = primaryIssue(status);
  const phase = issue?.phase ?? status.phase;
  const guidance = RECOVERY_GUIDANCE[normalizePhase(phase)] ?? "generic";
  return {
    phaseLabel: formatPhase(phase),
    message: issue?.message ?? null,
    detail: issue?.detail ?? null,
    recoveryTitle: t(`settings.update.recovery.${guidance}.title`),
    recoveryDetail: t(`settings.update.recovery.${guidance}.detail`),
  };
}

/**
 * Degraded health is a warning, not a precondition: the server accepts an
 * update while degraded, and updating is how a degraded device gets fixed.
 */
function healthNeedsAttention(health: HealthStatusPayload | null): boolean {
  return (
    health !== null &&
    (health.status === "degraded" ||
      health.persistence.write_error != null ||
      health.startup_error != null ||
      health.db_corruption_detected === true)
  );
}

function readinessItems(view: UpdateView): ReadinessItem[] {
  const usingUsb = activeTransport(view) === "usb_internet";
  const connected = usingUsb ? view.internet.usable : view.ssid.trim() !== "";
  const items: ReadinessItem[] = [
    {
      label: t("settings.update.readiness.item.source"),
      detail: t(
        usingUsb
          ? "settings.update.readiness.item.source_usb"
          : "settings.update.readiness.item.source_wifi",
      ),
      state: "ready",
    },
    {
      label: t("settings.update.readiness.item.connection"),
      detail: t(
        `settings.update.readiness.item.connection_${usingUsb ? "usb" : "wifi"}_${connected ? "ready" : "blocked"}`,
        usingUsb
          ? {
              interface:
                view.internet.interface_name ||
                t("settings.update.transport.usb_title"),
            }
          : undefined,
      ),
      state: connected ? "ready" : "blocked",
    },
  ];
  if (healthNeedsAttention(view.health)) {
    items.push({
      label: t("settings.update.readiness.item.health"),
      detail: t("settings.update.readiness.item.health_warning"),
      state: "attention",
    });
  }
  return items;
}

/** The start checklist, or the recovery checklist after a failed update. */
export function startReadiness(view: UpdateView): Readiness {
  const items = readinessItems(view);
  const blocked = items.some((item) => item.state === "blocked");
  const failure = view.status ? failureSummary(view.status) : null;
  if (failure) {
    const captured = failure.message
      ? failure.detail
        ? `${failure.message} — ${failure.detail}`
        : failure.message
      : failure.detail || failure.phaseLabel;
    return {
      title: t("settings.update.recovery.title"),
      summary: t(
        blocked
          ? "settings.update.recovery.summary_blocked"
          : "settings.update.recovery.summary_retry",
      ),
      stateLabel: t(
        blocked
          ? "maintenance.readiness.blocked"
          : "settings.update.state.failed",
      ),
      stateVariant: "bad",
      items: [
        {
          label: t("settings.update.recovery.item.failed_step"),
          detail: failure.phaseLabel,
          state: "attention",
        },
        {
          label: t("settings.update.recovery.item.captured_detail"),
          detail: captured,
          state: "attention",
        },
        {
          label: t("settings.update.recovery.item.next_step"),
          detail: blocked
            ? t("settings.update.recovery.item.next_step_blocked")
            : `${failure.recoveryTitle} — ${failure.recoveryDetail}`,
          state: blocked ? "blocked" : "attention",
        },
      ],
    };
  }
  const running = isRunning(view);
  const readiness = running ? "running" : blocked ? "blocked" : "ready";
  const warned =
    readiness === "ready" && items.some((item) => item.state === "attention");
  return {
    title: t("settings.update.readiness.title"),
    summary: t(
      warned
        ? "settings.update.readiness.summary_ready_with_warning"
        : `settings.update.readiness.summary_${readiness}`,
    ),
    stateLabel: t(`maintenance.readiness.${readiness}`),
    stateVariant: running || warned ? "warn" : blocked ? "bad" : "ok",
    items,
  };
}

export function canStart(view: UpdateView): boolean {
  if (isRunning(view)) {
    return false;
  }
  const recovering = view.status?.state === "failed";
  return (
    recovering || !readinessItems(view).some((item) => item.state === "blocked")
  );
}

export function startLabel(view: UpdateView): string {
  return t(
    view.status?.state === "failed"
      ? "settings.update.retry"
      : "settings.update.start",
  );
}

export function usbSummary(internet: UsbInternetStatusPayload): string {
  if (!internet.usable) {
    return t("settings.update.transport.usb_summary_unavailable");
  }
  return internet.interface_name
    ? t("settings.update.transport.usb_summary_interface", {
        interface: internet.interface_name,
      })
    : t("settings.update.transport.usb_summary");
}

function internetState(
  internet: UsbInternetStatusPayload,
): keyof typeof INTERNET_VARIANTS {
  if (internet.usable) {
    return "usable";
  }
  return internet.detected ? "detected" : "not_detected";
}

export function internetBadge(internet: UsbInternetStatusPayload): Badge {
  const state = internetState(internet);
  return {
    text: t(`settings.internet.state.${state}`),
    variant: INTERNET_VARIANTS[state],
  };
}

export function internetSummary(internet: UsbInternetStatusPayload): string {
  return t(`settings.internet.summary.${internetState(internet)}`);
}

export function internetRows(internet: UsbInternetStatusPayload): StatusRow[] {
  const yesNo = (value: boolean) =>
    t(value ? "settings.internet.bool.yes" : "settings.internet.bool.no");
  return statusRows([
    ["settings.internet.detected", yesNo(internet.detected)],
    ["settings.internet.usable", yesNo(internet.usable)],
    ["settings.internet.interface", internet.interface_name || null],
    ["settings.internet.connection", internet.connection_name || null],
    ["settings.internet.driver", internet.driver || null],
    ["settings.internet.addresses", internet.ipv4_addresses.join(", ") || null],
    ["settings.internet.gateway", internet.gateway || null],
    ["settings.internet.default_route", yesNo(internet.has_default_route)],
    ["settings.internet.diagnostic", internet.diagnostic],
  ]);
}

export function stateBadge(status: UpdateStatusPayload): Badge {
  return {
    text: t(`settings.update.state.${status.state}`),
    variant: STATE_VARIANTS[status.state],
  };
}

function transportValue(status: UpdateStatusPayload): string {
  if (status.transport === "usb_internet") {
    return status.uplink_interface
      ? t("settings.update.transport_value.usb_interface", {
          interface: status.uplink_interface,
        })
      : t("settings.update.transport_value.usb");
  }
  return status.ssid
    ? t("settings.update.transport_value.wifi_ssid", { ssid: status.ssid })
    : t("settings.update.transport_value.wifi");
}

export function currentStatusSummary(
  status: UpdateStatusPayload,
  health: HealthStatusPayload,
): string {
  const kind =
    status.state === "idle"
      ? health.status !== "ok" || health.persistence.write_error
        ? "attention"
        : "ready"
      : status.state;
  return t(`settings.update.current_status_summary.${kind}`);
}

const dateTime = (epoch: number | null | undefined) =>
  epoch == null ? null : formatEpochTimestamp(epoch);

/** The packaged assets' check: shown unless a failure had nothing to do with them. */
function assetsCheckText(status: UpdateStatusPayload): string | null {
  const assetIssue = status.issues.some((issue) =>
    ASSET_ISSUE_RE.test(`${issue.message} ${issue.detail}`),
  );
  if (
    !status.runtime.static_assets_hash ||
    (status.state === "failed" && !assetIssue)
  ) {
    return null;
  }
  return t(
    status.runtime.assets_verified
      ? "settings.update.runtime_assets_ok"
      : "settings.update.runtime_assets_bad",
  );
}

export function currentStatusRows(status: UpdateStatusPayload): StatusRow[] {
  const active = status.state !== "idle";
  const { runtime } = status;
  return statusRows([
    [
      "settings.update.transport_label",
      (status.transport === "usb_internet" || Boolean(status.ssid)) &&
        transportValue(status),
    ],
    ["settings.update.phase_label", active && formatPhase(status.phase)],
    ["settings.update.started_at", dateTime(status.started_at)],
    [
      "settings.update.phase_started_at",
      active && dateTime(status.phase_started_at),
    ],
    [
      "settings.update.phase_elapsed",
      active &&
        status.phase_elapsed_s != null &&
        formatDuration(status.phase_elapsed_s),
    ],
    ["settings.update.finished_at", dateTime(status.finished_at)],
    ["settings.update.last_success", dateTime(status.last_success_at)],
    [
      "settings.update.runtime_version",
      runtime.version !== "unknown" && (runtime.version || null),
    ],
    [
      "settings.update.runtime_commit",
      runtime.commit ? runtime.commit.slice(0, 12) : null,
    ],
    [
      "settings.update.runtime_assets",
      runtime.static_assets_hash
        ? runtime.static_assets_hash.slice(0, 12)
        : null,
    ],
    ["settings.update.runtime_assets_check", assetsCheckText(status)],
  ]);
}

/** Where an operator reinstalls the root side; the steps name the release tag. */
export const ROOT_SIDE_RUNBOOK_URL =
  "https://github.com/Skamba/VibeSensor/blob/main/docs/operational-runbooks.md#installing-a-releases-root-side";
export const ROOT_SIDE_IMAGE_COMMAND =
  "apps/server/scripts/push_root_side.sh pi@10.4.0.1";
export const ROOT_SIDE_GIT_COMMAND =
  "sudo apps/server/scripts/install_systemd_units.sh";

/**
 * The fix for root-side helpers and units that do not match the running app.
 * In-app updates replace only the venv, so an operator reinstalls them from
 * the release's tree (docs/operational-runbooks.md).
 */
export function rootSideFix(view: UpdateView) {
  if (view.health?.root_side.state !== "outdated") {
    return null;
  }
  const version = view.status?.runtime.version;
  const tag =
    version && version !== "unknown"
      ? `server-v${version}`
      : t("settings.update.root_side.this_release");
  return {
    summary: t("settings.update.root_side.summary", { tag }),
    imageStep: t("settings.update.root_side.image_step", { tag }),
    gitStep: t("settings.update.root_side.git_step", { tag }),
    runbookLabel: t("settings.update.root_side.runbook"),
  };
}

export function healthBadge(health: HealthStatusPayload): Badge {
  return {
    text: t(`settings.update.health.state.${health.status}`),
    variant: health.persistence.write_error
      ? "bad"
      : HEALTH_VARIANTS[health.status],
  };
}

export function healthSummary(health: HealthStatusPayload): string {
  const kind =
    health.persistence.write_error || health.status === "degraded"
      ? "degraded"
      : health.status === "warn"
        ? "warn"
        : "ok";
  return t(`settings.update.health_card_summary.${kind}`);
}

/**
 * Text for a health code the server sends, from `family.<code>` in the
 * catalog, with a `name:value` code read as `family.name.value`.
 * `generated/health_codes.ts` lists every code, and a test checks each has
 * text in both catalogs.
 */
function healthCodeText(
  family: "reason" | "subsystem" | "processing_state_value",
  code: string,
): string {
  return t(`settings.update.health.${family}.${code.replaceAll(":", ".")}`);
}

/** The affected subsystems, worst first: "Database: unhealthy (why)". */
function subsystemsText(health: HealthStatusPayload): string {
  return Object.entries(health.subsystems)
    .filter(([, subsystem]) => subsystem.status !== "ready")
    .sort(
      ([leftName, left], [rightName, right]) =>
        SUBSYSTEM_RANK[right.status] - SUBSYSTEM_RANK[left.status] ||
        leftName.localeCompare(rightName),
    )
    .map(([name, { status, reason_codes }]) => {
      const state = t(`settings.update.health.subsystem_state.${status}`);
      const reasons = reasonsText(reason_codes);
      return `${healthCodeText("subsystem", name)}: ${state}${reasons && ` (${reasons})`}`;
    })
    .join("; ");
}

function reasonsText(codes: readonly string[]): string {
  return codes.map((code) => healthCodeText("reason", code)).join(", ");
}

export function healthRows(health: HealthStatusPayload): StatusRow[] {
  const loss = health.data_loss;
  const lossy = loss.affected_sensors > 0;
  const { persistence } = health;
  const queueDepth = persistence.analysis_queue_depth ?? 0;
  const storing =
    persistence.analysis_in_progress ||
    Boolean(persistence.write_error) ||
    queueDepth > 0;
  return statusRows([
    [
      "settings.update.health.processing_state",
      healthCodeText("processing_state_value", health.processing_state),
    ],
    [
      "settings.update.health.processing_failures",
      health.processing_failures > 0 && formatInt(health.processing_failures),
    ],
    [
      "settings.update.health.reasons",
      reasonsText(health.degradation_reasons) || null,
    ],
    ["settings.update.health.subsystems", subsystemsText(health) || null],
    [
      "settings.update.health.affected_sensors",
      lossy &&
        t("settings.update.health.affected_sensors_value", {
          affected: formatInt(loss.affected_sensors),
          tracked: formatInt(loss.tracked_sensors),
        }),
    ],
    [
      "settings.update.health.data_loss",
      lossy &&
        t("settings.update.health.data_loss_value", {
          frames: formatInt(loss.frames_dropped),
          queue: formatInt(loss.queue_overflow_drops),
          server: formatInt(loss.server_queue_drops),
          parse: formatInt(loss.parse_errors),
        }),
    ],
    [
      "settings.update.health.persistence",
      storing &&
        (persistence.write_error || t("settings.update.health.persistence_ok")),
    ],
    [
      "settings.update.health.analysis",
      persistence.analysis_in_progress &&
        t("settings.update.health.analysis_in_progress"),
    ],
    [
      "settings.update.health.analysis_run",
      storing && (persistence.analysis_active_run_id || null),
    ],
    [
      "settings.update.health.analysis_started_at",
      storing && dateTime(persistence.analysis_started_at),
    ],
    [
      "settings.update.health.analysis_elapsed",
      storing &&
        persistence.analysis_elapsed_s != null &&
        formatDuration(persistence.analysis_elapsed_s),
    ],
    [
      "settings.update.health.analysis_queue_depth",
      queueDepth > 0 && formatInt(queueDepth),
    ],
  ]);
}

export function journeyStages(
  status: UpdateStatusPayload,
  view: UpdateView,
): Stage[] {
  const transport =
    status.state === "idle" ? activeTransport(view) : status.transport;
  return jobStages(
    "update",
    transport === "usb_internet" ? USB_STAGES : WIFI_STAGES,
    status.state,
    status.phase,
  );
}

export function latestAttemptRows(
  status: UpdateStatusPayload,
): StatusRow[] | null {
  if (status.state === "idle" || status.state === "running") {
    return null;
  }
  return statusRows([
    ["settings.update.started_at", dateTime(status.started_at)],
    ["settings.update.finished_at", dateTime(status.finished_at)],
    ["settings.update.transport_label", transportValue(status)],
    ["settings.update.exit_code", status.exit_code?.toString()],
  ]);
}

/** Placeholder for the updater log while it has no lines yet. */
export function logPlaceholder(
  status: UpdateStatusPayload,
): { title: string; body: string } | null {
  if (status.log_tail.length > 0) {
    return null;
  }
  const kind =
    status.state === "running" || status.state === "failed"
      ? status.state
      : "empty";
  return {
    title: t(`settings.update.log_${kind}_title`),
    body: t(`settings.update.log_${kind}_body`),
  };
}
