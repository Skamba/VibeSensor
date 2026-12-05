import { batch, computed, effect, signal } from "@preact/signals";

import { ApiError } from "../../api/http";
import { getHealthStatus } from "../../api/system";
import {
  cancelUpdate as cancelUpdateApi,
  getUpdateInternetStatus,
  getUpdateStatus,
  startUpdate as startUpdateApi,
} from "../../api/update";
import type {
  HealthStatusPayload,
  UpdateStatusPayload,
  UsbInternetStatusPayload,
} from "../../api/types";
import {
  activeView,
  errorMessage,
  settingsTab,
  showError,
} from "../../app_store";
import {
  UPDATE_POLL_INTERVAL_IDLE_MS,
  UPDATE_POLL_INTERVAL_RUNNING_MS,
} from "../../config";
import { t } from "../../i18n";
import { poll } from "../../poll";
import { RuntimeBoundaryError } from "../../runtime_boundary_validation";
import { uiLogger } from "../../ui_logger";
import {
  activeTransport,
  canStart,
  offlineInternetStatus,
  type Transport,
  type UpdateView,
} from "./update_model";

const status = signal<UpdateStatusPayload | null>(null);
const health = signal<HealthStatusPayload | null>(null);
const internet = signal<UsbInternetStatusPayload | null>(null);
export const transportChoice = signal<Transport>("wifi");
export const ssid = signal("");
export const password = signal("");
export const passwordVisible = signal(false);
/** Bumped to move focus to the SSID input. */
export const ssidFocusRequest = signal(0);

export const updateView = computed<UpdateView>(() => ({
  status: status.value,
  health: health.value,
  internet: internet.value ?? offlineInternetStatus(t),
  transportChoice: transportChoice.value,
  ssid: ssid.value,
}));

const tabVisible = computed(
  () =>
    activeView.value === "settingsView" && settingsTab.value === "updateTab",
);

let ssidHydrated = false;

const snapshots = poll({
  active: tabVisible,
  intervalMs: (last) =>
    last?.status.state === "running"
      ? UPDATE_POLL_INTERVAL_RUNNING_MS
      : UPDATE_POLL_INTERVAL_IDLE_MS,
  load: async () => {
    const [nextStatus, nextHealth, nextInternet] = await Promise.all([
      getUpdateStatus(),
      getHealthStatus(),
      getUpdateInternetStatus(),
    ]);
    return { status: nextStatus, health: nextHealth, internet: nextInternet };
  },
  onData: (snapshot) => {
    batch(() => {
      status.value = snapshot.status;
      health.value = snapshot.health;
      internet.value = snapshot.internet;
      // Prefill the SSID of the last Wi-Fi update once.
      if (!ssidHydrated) {
        ssidHydrated = true;
        if (
          snapshot.status.transport === "wifi" &&
          snapshot.status.ssid &&
          !ssid.value.trim()
        ) {
          ssid.value = snapshot.status.ssid;
        }
      }
    });
  },
  onError: (error) => {
    if (error instanceof RuntimeBoundaryError) {
      // The validator's detail is for developers; the driver gets catalog text.
      uiLogger.warn("Rejected a maintenance status response", error);
      showError(t("settings.update.invalid_response"));
      return;
    }
    showError(errorMessage(error, t("status.unavailable")));
  },
});

// While a job runs, the form follows the transport it actually uses.
effect(() => {
  const current = status.value;
  if (current?.state === "running") {
    transportChoice.value =
      current.transport === "usb_internet" ? "usb_internet" : "wifi";
  }
});

let startInFlight = false;
let cancelInFlight = false;

export async function startUpdate(): Promise<void> {
  if (startInFlight) {
    return;
  }
  const view = updateView.value;
  const transport = activeTransport(view);
  const wifiSsid = view.ssid.trim();
  if (transport === "wifi" && !wifiSsid) {
    settingsTab.value = "updateTab";
    ssidFocusRequest.value += 1;
    return;
  }
  if (!canStart(view, t)) {
    return;
  }
  startInFlight = true;
  try {
    await startUpdateApi(
      transport === "wifi"
        ? { transport, ssid: wifiSsid, password: password.value }
        : { transport, password: "" },
    );
    password.value = "";
    await snapshots.refresh();
  } catch (error) {
    showError(
      error instanceof ApiError && error.status === 409
        ? t("settings.update.already_running")
        : `${t("settings.update.start_failed")}\n${errorMessage(error, String(error))}`,
    );
  } finally {
    startInFlight = false;
  }
}

export async function cancelUpdate(): Promise<void> {
  if (cancelInFlight) {
    return;
  }
  cancelInFlight = true;
  try {
    await cancelUpdateApi();
  } catch {
    // The job may already be finishing; the refresh below resyncs.
  }
  try {
    await snapshots.refresh();
  } finally {
    cancelInFlight = false;
  }
}
