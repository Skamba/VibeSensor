import type {
  ObdDevicePayload,
  ObdStatusPayload,
  SpeedSourceKind,
  SpeedSourceRequest,
  SpeedSourceStatusPayload,
} from "../../api/types";
import { fmt, formatSpeed, speedUnit } from "../../format";
import { t } from "../../i18n";
import {
  fallbackReasonKey,
  noLiveSpeedReasonKey,
  resolveEffectiveSpeedSource,
  type SpeedSourceSnapshot,
} from "../../speed_source";

/** Pure text, validation, and ordering for the speed source page. */

export interface ChoiceState {
  selected: boolean;
  state: "active" | "draft" | "error" | null;
  badge: string | null;
}

export interface DeviceBadge {
  label: string;
  active: boolean;
}

const CONNECTION_STATE_KEYS: Record<string, string> = {
  connected: "settings.speed.state_connected",
  disabled: "settings.speed.state_disabled",
  disconnected: "settings.speed.state_disconnected",
  stale: "settings.speed.state_stale",
};
const MAC_RE = /^([0-9a-f]{2}[:-]){5}[0-9a-f]{2}$/i;

export const SOURCE_TITLE_KEYS: Record<SpeedSourceKind, string> = {
  gps: "settings.speed.gps",
  obd2: "settings.speed.obd",
  manual: "settings.speed.manual",
};

/** The saved choice, named as its card is. */
export function selectedSourceLabel(source: SpeedSourceKind): string {
  return t(SOURCE_TITLE_KEYS[source]);
}

/**
 * Where the app's speed comes from right now, with that speed: the saved live
 * source, the typed-in speed, the typed-in fallback standing in for a live
 * source that gives none (and why), or no speed at all.
 */
export function liveSourceText(input: {
  settings: SpeedSourceSnapshot;
  status: SpeedSourceStatusPayload | null;
  /** The live source's current speed, km/h. */
  liveSpeedKph: number | null;
}): string {
  const { settings, status } = input;
  const speed = (kph: number | null) => formatSpeed(kph, 1);
  const reason = fallbackReasonKey(settings, status);
  if (reason) {
    return t("settings.speed.live_fallback", {
      reason: t(reason),
      speed: speed(settings.manualSpeedKph),
    });
  }
  const effective = resolveEffectiveSpeedSource(settings);
  if (effective === "manual") {
    return t("settings.speed.live_manual", {
      speed: speed(settings.manualSpeedKph),
    });
  }
  if (effective === "gps" || effective === "obd2") {
    const source = selectedSourceLabel(effective);
    return input.liveSpeedKph === null
      ? t("settings.speed.live_waiting", { source })
      : t("settings.speed.live_source", {
          source,
          speed: speed(input.liveSpeedKph),
        });
  }
  return t("settings.speed.live_none", {
    reason: t(noLiveSpeedReasonKey(settings.speedSource, status)),
  });
}

export function choiceState(options: {
  active: boolean;
  pending: boolean;
  error: boolean;
}): ChoiceState {
  const { active, pending, error } = options;
  return {
    selected: active,
    state: error ? "error" : pending ? "draft" : active ? "active" : null,
    badge: pending
      ? t("settings.speed.choice_pending")
      : active
        ? t("settings.speed.choice_active")
        : null,
  };
}

export function configuredDeviceText(
  mac: string | null,
  name: string | null,
): string {
  if (name && mac) {
    return `${name} (${mac})`;
  }
  return name ?? mac ?? t("settings.speed.obd_not_configured");
}

export function hasReadableName(device: ObdDevicePayload): boolean {
  const name = device.name?.trim();
  return Boolean(name) && !MAC_RE.test(name ?? "");
}

/** Connected, then paired, then named adapters first; then by name and MAC. */
export function compareDevices(
  left: ObdDevicePayload,
  right: ObdDevicePayload,
): number {
  const rank = (device: ObdDevicePayload) => [
    Number(!device.connected),
    Number(!device.paired),
    Number(!hasReadableName(device)),
  ];
  const [a, b] = [rank(left), rank(right)];
  for (let index = 0; index < a.length; index += 1) {
    if (a[index] !== b[index]) {
      return a[index] - b[index];
    }
  }
  const leftName = left.name?.trim() || left.mac_address;
  const rightName = right.name?.trim() || right.mac_address;
  return (
    leftName.localeCompare(rightName) ||
    left.mac_address.localeCompare(right.mac_address)
  );
}

export function deviceBadges(
  device: ObdDevicePayload,
  configuredMac: string | null,
): DeviceBadge[] {
  const badges: Array<[applies: boolean, name: string, active: boolean]> = [
    [device.mac_address === configuredMac, "configured", true],
    [device.paired, "paired", false],
    [device.trusted, "trusted", false],
    [device.connected, "connected", true],
  ];
  return badges
    .filter(([applies]) => applies)
    .map(([, name, active]) => ({
      label: t(`settings.speed.obd_${name}_badge`),
      active,
    }));
}

export function deviceActionLabel(
  device: ObdDevicePayload,
  pairingMac: string | null,
): string {
  if (pairingMac === device.mac_address) {
    return t("settings.speed.obd_pairing");
  }
  return t(
    device.paired && device.trusted
      ? "settings.speed.obd_use"
      : "settings.speed.obd_pair_and_use",
  );
}

/** The highest manual speed the server takes, in km/h. */
const MAX_MANUAL_SPEED_KMH = 500;

/** A saved manual speed (km/h) as the field shows it, in the display unit. */
export function manualSpeedFieldValue(speedKph: number | null): string {
  if (speedKph == null) {
    return "";
  }
  // Two decimals in m/s read back as the same 0.1 km/h when saved again.
  return String(
    speedUnit.value === "mps"
      ? Math.round((speedKph / 3.6) * 100) / 100
      : speedKph,
  );
}

/** The highest manual speed the field accepts, in the display unit. */
export function maxManualSpeed(): number {
  return speedUnit.value === "mps"
    ? Math.floor((MAX_MANUAL_SPEED_KMH / 3.6) * 10) / 10
    : MAX_MANUAL_SPEED_KMH;
}

/** What stops a save, and the control to focus for it. */
export type SaveProblem = "manual_speed" | "stale_timeout" | "obd_device";

export type SaveCheck =
  | { ok: true; request: SpeedSourceRequest }
  | { ok: false; problem: SaveProblem };

/**
 * Validates the draft before saving. The radio draft wins; otherwise the
 * configured source is kept (a manual fallback does not switch to manual).
 * The manual speed is typed in the display unit and saved in km/h.
 */
export function checkSave(draft: {
  source: SpeedSourceKind;
  manualSpeed: string;
  staleTimeout: string;
  obdDeviceMac: string | null;
}): SaveCheck {
  const manualRaw = draft.manualSpeed.trim();
  const manualValue = Number(manualRaw);
  const manualKph =
    speedUnit.value === "mps"
      ? Math.round(manualValue * 3.6 * 10) / 10
      : manualValue;
  const manualSpeedKph =
    Number.isFinite(manualKph) &&
    manualKph > 0 &&
    manualKph <= MAX_MANUAL_SPEED_KMH
      ? manualKph
      : null;
  if (
    manualSpeedKph === null &&
    (draft.source === "manual" || manualRaw !== "")
  ) {
    return { ok: false, problem: "manual_speed" };
  }
  const staleRaw = draft.staleTimeout.trim();
  const staleValue = Number(staleRaw);
  const staleValid =
    staleRaw !== "" &&
    Number.isFinite(staleValue) &&
    staleValue >= 3 &&
    staleValue <= 120;
  if (draft.source !== "manual" && !staleValid) {
    return { ok: false, problem: "stale_timeout" };
  }
  if (draft.source === "obd2" && !draft.obdDeviceMac) {
    return { ok: false, problem: "obd_device" };
  }
  const request: SpeedSourceRequest = {
    manual_speed_kph: manualSpeedKph,
    speed_source: draft.source,
  };
  if (staleValid) {
    request.stale_timeout_s = staleValue;
  }
  return { ok: true, request };
}

function yesNo(value: boolean): string {
  return t(
    value ? "settings.speed.fallback_yes" : "settings.speed.fallback_no",
  );
}

function ageText(seconds: number | null): string | null {
  return seconds != null
    ? t("settings.speed.last_update_value", {
        value: {
          number: seconds,
          options: { minimumFractionDigits: 1, maximumFractionDigits: 1 },
        },
      })
    : null;
}

function knownText(
  keys: Record<string, string>,
  code: string | null | undefined,
): string | null | undefined {
  return code && keys[code] ? t(keys[code]) : code;
}

const withUnit = (
  value: number | null | undefined,
  digits: number,
  unit: string,
) => (value == null ? null : `${fmt(value, digits)}${unit}`);

/** A diagnostics row: its element id, label key, and value read from the status. */
type Diagnostic<Status> = [
  id: string,
  labelKey: string,
  read: (status: Status) => string | null | undefined,
];

const GPS_DIAGNOSTICS: ReadonlyArray<Diagnostic<SpeedSourceStatusPayload>> = [
  [
    "gpsStatusState",
    "settings.speed.connection_state",
    (gps) => knownText(CONNECTION_STATE_KEYS, gps.connection_state),
  ],
  ["gpsStatusDevice", "settings.speed.device", (gps) => gps.device],
  [
    "gpsStatusLastUpdate",
    "settings.speed.last_update",
    (gps) =>
      ageText(gps.last_update_age_s) ?? t("settings.speed.last_update_never"),
  ],
  [
    "gpsStatusRawSpeed",
    "settings.speed.raw_speed",
    (gps) => formatSpeed(gps.raw_speed_kmh, 1),
  ],
  [
    "gpsStatusEffectiveSpeed",
    "settings.speed.effective_speed",
    (gps) => formatSpeed(gps.effective_speed_kmh, 1),
  ],
  ["gpsStatusLastError", "settings.speed.last_error", (gps) => gps.last_error],
  [
    "gpsStatusReconnect",
    "settings.speed.reconnect_in",
    (gps) => withUnit(gps.reconnect_delay_s, 1, "s"),
  ],
  [
    "gpsStatusFallback",
    "settings.speed.fallback_active",
    (gps) => yesNo(gps.fallback_active),
  ],
];

const OBD_POLL_MODE_KEYS: Record<string, string> = {
  rpm_only: "settings.speed.obd_mode_rpm_only",
  rpm_only_backoff: "settings.speed.obd_mode_rpm_only_backoff",
  rpm_priority: "settings.speed.obd_mode_rpm_priority",
  rpm_priority_backoff: "settings.speed.obd_mode_rpm_priority_backoff",
};

const OBD_DIAGNOSTICS: ReadonlyArray<Diagnostic<ObdStatusPayload>> = [
  [
    "obdStatusConfiguredDevice",
    "settings.speed.obd_configured_device",
    (obd) =>
      configuredDeviceText(
        obd.configured_device_mac,
        obd.configured_device_name,
      ),
  ],
  ["obdStatusPairing", "settings.speed.obd_paired", (obd) => yesNo(obd.paired)],
  [
    "obdStatusTrusted",
    "settings.speed.obd_trusted",
    (obd) => yesNo(obd.trusted),
  ],
  [
    "obdStatusConnected",
    "settings.speed.obd_connected",
    (obd) => yesNo(obd.connected),
  ],
  [
    "obdStatusRfcommChannel",
    "settings.speed.obd_rfcomm_channel",
    (obd) => obd.rfcomm_channel?.toString(),
  ],
  [
    "obdStatusLastRpm",
    "settings.speed.obd_last_rpm",
    (obd) => withUnit(obd.last_rpm, 0, ""),
  ],
  [
    "obdStatusRpmAge",
    "settings.speed.obd_rpm_age",
    (obd) => ageText(obd.rpm_sample_age_s),
  ],
  [
    "obdStatusTargetCadence",
    "settings.speed.obd_target_cadence",
    ({ rpm_target_interval_ms: interval }) =>
      interval != null && interval > 0
        ? `${fmt(1000 / interval, 1)} Hz (${fmt(interval, 0)} ms)`
        : null,
  ],
  [
    "obdStatusEffectiveCadence",
    "settings.speed.obd_effective_cadence",
    (obd) => withUnit(obd.rpm_effective_hz, 1, " Hz"),
  ],
  [
    "obdStatusRequestRtt",
    "settings.speed.obd_request_rtt",
    (obd) => withUnit(obd.request_rtt_ms, 0, " ms"),
  ],
  [
    "obdStatusTimeouts",
    "settings.speed.obd_timeouts",
    (obd) => String(obd.timeout_count),
  ],
  [
    "obdStatusErrors",
    "settings.speed.obd_errors",
    (obd) => String(obd.error_count),
  ],
  [
    "obdStatusMode",
    "settings.speed.obd_mode",
    (obd) => knownText(OBD_POLL_MODE_KEYS, obd.poll_mode),
  ],
  [
    "obdStatusBackoff",
    "settings.speed.obd_backoff_active",
    (obd) => yesNo(obd.backoff_active),
  ],
  [
    "obdStatusRawResponse",
    "settings.speed.obd_raw_response",
    (obd) => obd.last_raw_response,
  ],
  [
    "obdStatusDebugHint",
    "settings.speed.obd_debug_hint",
    (obd) => obd.debug_hint,
  ],
];

export interface DiagnosticRow {
  id: string;
  label: string;
  value: string;
}

function diagnosticRows<Status>(
  diagnostics: ReadonlyArray<Diagnostic<Status>>,
  status: Status | null,
): DiagnosticRow[] {
  return diagnostics.map(([id, labelKey, read]) => ({
    id,
    label: t(labelKey),
    value: (status && read(status)) ?? "--",
  }));
}

export function gpsDiagnostics(
  status: SpeedSourceStatusPayload | null,
): DiagnosticRow[] {
  return diagnosticRows(GPS_DIAGNOSTICS, status);
}

export function obdDiagnostics(obd: ObdStatusPayload | null): DiagnosticRow[] {
  return diagnosticRows(OBD_DIAGNOSTICS, obd);
}
