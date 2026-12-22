import type { ComponentChildren, TargetedKeyboardEvent } from "preact";
import { useEffect, useRef } from "preact/hooks";

import {
  ADVANCED_SETTINGS_TAB_IDS,
  type AdvancedSettingsTabId,
  activeView,
  confirmation,
  DAILY_SETTINGS_TAB_IDS,
  dismissHotspotHint,
  errorBanner,
  errorMessage,
  hotspotHintVisible,
  isAdvancedSettingsTab,
  isDemoMode,
  loadPreferences,
  navigate,
  type SettingsTabId,
  settingsTab,
  settleConfirmation,
  showError,
  VIEW_IDS,
  type ViewId,
} from "./app_store";
import { t } from "./i18n";
import { loadLocationCodes, payloadError, wsState } from "./live_store";
import { startLive } from "./live_transport";
import { useModalDialog } from "./modal_dialog";
import { Analysis } from "./pages/analysis/Analysis";
import { Cars } from "./pages/cars/Cars";
import { openWizard } from "./pages/cars/wizard_store";
import { Dashboard, DriveAlerts } from "./pages/dashboard/Dashboard";
import { actionBar, health } from "./pages/dashboard/dashboard_store";
import { EspFlash } from "./pages/esp_flash/EspFlash";
import { History } from "./pages/history/History";
import { Preferences } from "./pages/preferences/Preferences";
import { Sensors } from "./pages/sensors/Sensors";
import { Spectrum } from "./pages/spectrum/Spectrum";
import { SpeedSource } from "./pages/speed_source/SpeedSource";
import { SystemUpdate } from "./pages/update/Update";
import { loadCars, loadSpeedSource } from "./settings_store";
import type { WsUiState } from "./ws";

const NAV: Record<ViewId, { tabId: string; labelKey: string }> = {
  dashboardView: { tabId: "tab-dashboard", labelKey: "nav.live" },
  historyView: { tabId: "tab-history", labelKey: "nav.history" },
  settingsView: { tabId: "tab-settings", labelKey: "nav.settings" },
};

/** The top strip: the daily tabs, then one tab holding the advanced ones. */
const ADVANCED_TAB = "advancedTab";
type SettingsStripId =
  | (typeof DAILY_SETTINGS_TAB_IDS)[number]
  | typeof ADVANCED_TAB;
const SETTINGS_STRIP_IDS: readonly SettingsStripId[] = [
  ...DAILY_SETTINGS_TAB_IDS,
  ADVANCED_TAB,
];

const SETTINGS_TAB_LABEL_KEYS: Record<SettingsTabId | SettingsStripId, string> =
  {
    carTab: "settings.tab.car",
    speedSourceTab: "settings.tab.speed_source",
    sensorsTab: "settings.tab.sensors",
    generalTab: "settings.tab.general",
    advancedTab: "settings.tab.advanced",
    updateTab: "settings.tab.update",
    analysisTab: "settings.tab.analysis",
    espFlashTab: "settings.tab.esp_flash",
  };

/** The Advanced tab reopens on the advanced page that was open last. */
let lastAdvancedTab: AdvancedSettingsTabId = ADVANCED_SETTINGS_TAB_IDS[0];

const WS_STATUS: Record<WsUiState, { key: string; variant: string }> = {
  connecting: { key: "ws.connecting", variant: "muted" },
  connected: { key: "ws.connected", variant: "ok" },
  no_data: { key: "ws.connected", variant: "ok" },
  reconnecting: { key: "ws.reconnecting", variant: "warn" },
  stale: { key: "ws.stale", variant: "bad" },
};

/**
 * A row of tabs (WAI-ARIA tabs): arrows, Home and End move between them and
 * open the one they land on. `data` is the attribute that names each tab.
 */
function TabRow<T extends string>(props: {
  class: string;
  tabClass: string;
  data: `data-${string}`;
  ids: readonly T[];
  selected: string;
  onSelect: (id: T) => void;
  labelKey: (id: T) => string;
  label?: string;
  tabId?: (id: T) => string;
}) {
  const { ids, selected, onSelect } = props;
  const onKeyDown = (
    event: TargetedKeyboardEvent<HTMLButtonElement>,
    index: number,
  ) => {
    const targets: Record<string, number> = {
      ArrowRight: index + 1,
      ArrowLeft: index - 1,
      Home: 0,
      End: ids.length - 1,
    };
    const target = targets[event.key];
    if (target === undefined) {
      return;
    }
    event.preventDefault();
    const next = (target + ids.length) % ids.length;
    onSelect(ids[next]);
    const sibling = event.currentTarget.parentElement?.children[next];
    if (sibling instanceof HTMLElement) {
      sibling.focus();
    }
  };
  return (
    <div class={props.class} aria-label={props.label} role="tablist">
      {ids.map((id, index) => (
        <button
          key={id}
          type="button"
          class={props.tabClass}
          {...{ [props.data]: id }}
          id={props.tabId?.(id)}
          role="tab"
          aria-controls={id}
          aria-selected={selected === id ? "true" : "false"}
          tabIndex={selected === id ? 0 : -1}
          onClick={() => onSelect(id)}
          onKeyDown={(event) => onKeyDown(event, index)}
        >
          <span>{t(props.labelKey(id))}</span>
        </button>
      ))}
    </div>
  );
}

function Header() {
  return (
    <div class="site-header__main">
      <h1 class="title" aria-label="VibeSensor">
        <picture class="brandmark">
          <source
            srcSet="/branding/vibesensor-logo-header-dark.svg"
            media="(prefers-color-scheme: dark)"
          />
          <img
            src="/branding/vibesensor-logo-header-light.svg"
            alt="VibeSensor"
            width="222"
            height="46"
          />
        </picture>
      </h1>
      <TabRow
        class="menu"
        tabClass="menu-btn"
        data="data-view"
        label={t("nav.label")}
        ids={VIEW_IDS}
        selected={activeView.value}
        onSelect={navigate}
        labelKey={(id) => NAV[id].labelKey}
        tabId={(id) => NAV[id].tabId}
      />
      <StatusPills />
    </div>
  );
}

/**
 * Connection and run health on every view; while a run records, a red pill
 * with its elapsed time, so the recording shows wherever the page is.
 */
function StatusPills() {
  const problem = payloadError.value;
  const link = problem
    ? {
        text: t(
          problem.kind === "server_build_failed"
            ? "ws.payload_build_failed_pill"
            : "ws.payload_error_pill",
        ),
        variant: "bad",
      }
    : {
        text: t(WS_STATUS[wsState.value].key),
        variant: WS_STATUS[wsState.value].variant,
      };
  const live = health.value;
  const bar = actionBar.value;
  const recordingNow = bar.state === "recording" || bar.state === "stopping";
  return (
    <div class="site-header__status">
      <div
        id="linkState"
        class="pill"
        data-variant={link.variant}
        aria-live="polite"
      >
        {link.text}
      </div>
      {recordingNow ? (
        <div id="shellRecordingPill" class="pill pill--recording">
          <span class="pill__dot" aria-hidden="true" />
          {t("dashboard.bar.recording")} {bar.elapsed}
        </div>
      ) : (
        <div
          id="shellLiveStatus"
          class="pill"
          data-variant={live.variant}
          aria-live="polite"
        >
          {live.text}
        </div>
      )}
    </div>
  );
}

function ErrorBanner() {
  const message = errorBanner.value;
  return (
    <div
      id="appErrorBanner"
      class="connection-banner app-error-banner"
      hidden={message === null}
      data-variant={message === null ? undefined : "bad"}
      aria-live="assertive"
      role="alert"
    >
      {message ?? ""}
    </div>
  );
}

function HotspotHint() {
  if (!hotspotHintVisible.value) {
    return null;
  }
  return (
    <div
      id="hotspotHint"
      class="connection-banner hotspot-hint"
      data-variant="muted"
    >
      <span>{t("shell.hotspot_hint")}</span>
      <button type="button" class="btn btn--muted" onClick={dismissHotspotHint}>
        {t("shell.hotspot_hint_dismiss")}
      </button>
    </div>
  );
}

function ConfirmationDialog() {
  const pending = confirmation.value;
  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const confirmRef = useRef<HTMLButtonElement | null>(null);
  useModalDialog(dialogRef, pending !== null);
  useEffect(() => {
    confirmRef.current?.focus();
  }, [pending]);
  return (
    <dialog
      class="app-modal-layer"
      role="alertdialog"
      aria-modal="true"
      aria-labelledby="confirmationDialogTitle"
      aria-describedby="confirmationDialogMessage"
      ref={dialogRef}
      onCancel={(event) => {
        // Escape: answer "no" here, so the dialog only closes through the store.
        event.preventDefault();
        settleConfirmation(false);
      }}
    >
      {pending === null ? null : (
        <>
          <div
            class="app-modal-backdrop"
            aria-hidden="true"
            onClick={() => settleConfirmation(false)}
          />
          <div class="panel card confirmation-dialog">
            <div class="confirmation-dialog__body">
              <strong
                id="confirmationDialogTitle"
                class="confirmation-dialog__title"
              >
                {t("actions.confirm_title")}
              </strong>
              <p
                id="confirmationDialogMessage"
                class="confirmation-dialog__message"
              >
                {pending.message}
              </p>
            </div>
            <div class="confirmation-dialog__actions">
              <button
                type="button"
                class="btn"
                onClick={() => settleConfirmation(false)}
              >
                {t("actions.cancel")}
              </button>
              <button
                type="button"
                class="btn btn--danger"
                onClick={() => settleConfirmation(true)}
                ref={confirmRef}
              >
                {t("actions.confirm")}
              </button>
            </div>
          </div>
        </>
      )}
    </dialog>
  );
}

function View(props: { id: ViewId; children: ComponentChildren }) {
  return (
    <section
      id={props.id}
      class="view"
      role="tabpanel"
      aria-labelledby={NAV[props.id].tabId}
      hidden={activeView.value !== props.id}
    >
      {props.children}
    </section>
  );
}

function SettingsTabs() {
  const current = settingsTab.value;
  if (isAdvancedSettingsTab(current)) {
    lastAdvancedTab = current;
  }
  const selected: SettingsStripId = isAdvancedSettingsTab(current)
    ? ADVANCED_TAB
    : current;
  const activate = (id: SettingsStripId) => {
    settingsTab.value = id === ADVANCED_TAB ? lastAdvancedTab : id;
  };
  return (
    <TabRow
      class="settings-tabs"
      tabClass="settings-tab"
      data="data-settings-tab"
      ids={SETTINGS_STRIP_IDS}
      selected={selected}
      onSelect={activate}
      labelKey={(id) => SETTINGS_TAB_LABEL_KEYS[id]}
    />
  );
}

/** Maintenance and tuning pages, one at a time under a second tab row. */
function AdvancedSettings() {
  const current = settingsTab.value;
  return (
    <div
      id={ADVANCED_TAB}
      class="settings-tab-panel settings-advanced"
      role="tabpanel"
      hidden={!isAdvancedSettingsTab(current)}
    >
      <p class="subtle settings-advanced__intro">
        {t("settings.advanced.intro")}
      </p>
      <TabRow
        class="settings-subtabs"
        tabClass="settings-subtab"
        data="data-settings-subtab"
        label={t("settings.tab.advanced")}
        ids={ADVANCED_SETTINGS_TAB_IDS}
        selected={current}
        onSelect={(id) => {
          settingsTab.value = id;
        }}
        labelKey={(id) => SETTINGS_TAB_LABEL_KEYS[id]}
      />
      <SettingsTab id="updateTab">
        <SystemUpdate />
      </SettingsTab>
      <SettingsTab id="analysisTab">
        <Analysis />
      </SettingsTab>
      <SettingsTab id="espFlashTab">
        <EspFlash />
      </SettingsTab>
    </div>
  );
}

function SettingsTab(props: {
  id: SettingsTabId;
  children: ComponentChildren;
}) {
  return (
    <div
      id={props.id}
      class="settings-tab-panel"
      role="tabpanel"
      hidden={settingsTab.value !== props.id}
    >
      {props.children}
    </div>
  );
}

function openAddCar(): void {
  navigate("settingsView", "carTab");
  void openWizard();
}

export function App() {
  const degraded =
    payloadError.value !== null ||
    wsState.value === "reconnecting" ||
    wsState.value === "stale";
  return (
    <div class="wrap" data-connection-state={degraded ? "degraded" : "live"}>
      <header class="site-header">
        <Header />
        <DriveAlerts onLive={activeView.value === "dashboardView"} />
      </header>
      <HotspotHint />
      <ErrorBanner />
      <View id="dashboardView">
        <Dashboard spectrum={<Spectrum />} onAddCar={openAddCar} />
      </View>
      <View id="historyView">
        <div class="panel card">
          <History />
        </div>
      </View>
      <View id="settingsView">
        <SettingsTabs />
        <SettingsTab id="carTab">
          <Cars />
        </SettingsTab>
        <SettingsTab id="speedSourceTab">
          <SpeedSource />
        </SettingsTab>
        <SettingsTab id="sensorsTab">
          <Sensors />
        </SettingsTab>
        <SettingsTab id="generalTab">
          <Preferences />
        </SettingsTab>
        <AdvancedSettings />
      </View>
      <ConfirmationDialog />
    </div>
  );
}

function runStartupTask(name: string, task: () => Promise<unknown>): void {
  void task().catch((error: unknown) => {
    console.warn(`UI startup task failed: ${name}`, error);
  });
}

/** Loads shared settings and connects the live feed (demo mode skips the server). */
export function startApp(): void {
  if (!isDemoMode()) {
    runStartupTask("load preferences", loadPreferences);
    runStartupTask("load location codes", loadLocationCodes);
    runStartupTask("hydrate dashboard state", () =>
      Promise.all([loadCars(), loadSpeedSource()]).catch((error: unknown) => {
        showError(errorMessage(error, t("status.view_load_failed")));
        throw error;
      }),
    );
  }
  startLive();
}
