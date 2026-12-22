import { computed, type ReadonlySignal, signal } from "@preact/signals";

import { InvalidResponseError, NetworkError } from "./api/http";
import {
  getSettingsLanguage,
  getSettingsSpeedUnit,
  setSettingsLanguage,
  setSettingsSpeedUnit,
} from "./api/settings";
import type { Feedback } from "./components/feedback";
import { type SpeedUnit, speedUnit, speedUnitText } from "./format";
import { lang, normalizeLang, setLanguage, t } from "./i18n";

/** Shell-wide state: navigation, error banner, confirmation, preferences. */

export const VIEW_IDS = [
  "dashboardView",
  "historyView",
  "settingsView",
] as const;
export type ViewId = (typeof VIEW_IDS)[number];

/** Settings used day to day, in the order they are needed. */
export const DAILY_SETTINGS_TAB_IDS = [
  "carTab",
  "speedSourceTab",
  "sensorsTab",
  "generalTab",
] as const;
/** Rarely needed maintenance and tuning, grouped under one Advanced tab. */
export const ADVANCED_SETTINGS_TAB_IDS = [
  "updateTab",
  "analysisTab",
  "espFlashTab",
] as const;
const SETTINGS_TAB_IDS = [
  ...DAILY_SETTINGS_TAB_IDS,
  ...ADVANCED_SETTINGS_TAB_IDS,
] as const;
export type SettingsTabId = (typeof SETTINGS_TAB_IDS)[number];
export type AdvancedSettingsTabId = (typeof ADVANCED_SETTINGS_TAB_IDS)[number];

export function isAdvancedSettingsTab(
  id: SettingsTabId,
): id is AdvancedSettingsTabId {
  return (ADVANCED_SETTINGS_TAB_IDS as readonly string[]).includes(id);
}

export function isDemoMode(): boolean {
  return new URLSearchParams(globalThis.location?.search).has("demo");
}

export const activeView = signal<ViewId>("dashboardView");
export const settingsTab = signal<SettingsTabId>("carTab");
/** Whether the settings tab *id* is on screen. */
export function settingsTabVisible(id: SettingsTabId): ReadonlySignal<boolean> {
  return computed(
    () => activeView.value === "settingsView" && settingsTab.value === id,
  );
}

export const errorBanner = signal<string | null>(null);

/**
 * What to show for a failed request: the server's own detail when it sent one,
 * catalog text for a timeout, a cancel or an unreadable answer (their
 * `message` is English and meant for the console), else `fallback`.
 */
export function errorMessage(error: unknown, fallback: string): string {
  if (error instanceof DOMException && error.name === "TimeoutError") {
    return t("status.request_timed_out");
  }
  if (error instanceof DOMException && error.name === "AbortError") {
    return t("status.request_cancelled");
  }
  if (error instanceof InvalidResponseError) {
    return t("status.invalid_response");
  }
  if (error instanceof NetworkError) {
    return t("status.network_error");
  }
  return error instanceof Error && error.message ? error.message : fallback;
}

// --- Navigation -----------------------------------------------------------

const viewLoaders = new Map<ViewId, Array<() => Promise<unknown>>>();
let navigationToken = 0;

/** Registers data a view needs before it is shown (latest navigation wins). */
export function onViewEnter(view: ViewId, load: () => Promise<unknown>): void {
  viewLoaders.set(view, [...(viewLoaders.get(view) ?? []), load]);
}

export function navigate(view: ViewId, tab?: SettingsTabId): void {
  if (tab) {
    settingsTab.value = tab;
  }
  const show = () => {
    activeView.value = view;
    // A deep link (e.g. Live's "Place 3 sensors") opens its tab at the top,
    // not at the scroll offset the page it came from had.
    if (tab) {
      globalThis.scrollTo?.({ top: 0 });
    }
  };
  const token = ++navigationToken;
  const loaders = viewLoaders.get(view);
  if (!loaders) {
    show();
    return;
  }
  Promise.all(loaders.map((load) => load())).then(
    () => {
      if (token === navigationToken) {
        show();
      }
    },
    (error: unknown) => {
      if (token === navigationToken) {
        showError(errorMessage(error, t("status.view_load_failed")));
      }
    },
  );
}

// --- Error banner and confirmation -----------------------------------------

const ERROR_BANNER_MS = 5000;
let errorBannerTimer: ReturnType<typeof setTimeout> | undefined;

export function showError(message: string): void {
  clearTimeout(errorBannerTimer);
  errorBanner.value = message;
  errorBannerTimer = setTimeout(() => {
    errorBanner.value = null;
  }, ERROR_BANNER_MS);
}

interface PendingConfirmation {
  message: string;
  resolve(confirmed: boolean): void;
}

const confirmationQueue: PendingConfirmation[] = [];
export const confirmation = signal<PendingConfirmation | null>(null);

/** Asks the user to confirm `message`; requests queue one dialog at a time. */
export function requestConfirmation(message: string): Promise<boolean> {
  return new Promise((resolve) => {
    confirmationQueue.push({ message, resolve });
    if (confirmation.value === null) {
      confirmation.value = confirmationQueue.shift() ?? null;
    }
  });
}

export function settleConfirmation(confirmed: boolean): void {
  const current = confirmation.value;
  if (current === null) {
    return;
  }
  confirmation.value = confirmationQueue.shift() ?? null;
  current.resolve(confirmed);
}

// --- First-load hotspot hint ------------------------------------------------

const HOTSPOT_HINT_KEY = "vibesensor.hotspotHintDismissed";

function hotspotHintDismissed(): boolean {
  try {
    return globalThis.localStorage?.getItem(HOTSPOT_HINT_KEY) === "1";
  } catch {
    return false;
  }
}

/** Until dismissed: the phone may report "no internet" on the hotspot; stay connected. */
export const hotspotHintVisible = signal<boolean>(
  !isDemoMode() && !hotspotHintDismissed(),
);

export function dismissHotspotHint(): void {
  hotspotHintVisible.value = false;
  try {
    globalThis.localStorage?.setItem(HOTSPOT_HINT_KEY, "1");
  } catch {
    // Remembering the dismissal is a per-browser convenience only.
  }
}

// --- Preferences (language and speed unit) ---------------------------------

interface Preference {
  /** What the select shows; differs from the active value while a save runs. */
  selected: ReadonlySignal<string>;
  feedback: ReadonlySignal<Feedback | null>;
  /** Applies the value stored on the Pi. */
  load(): Promise<void>;
  save(value: string): Promise<void>;
}

/**
 * A setting stored on the Pi and used as soon as it is saved. It counts its
 * saves: only the latest one's answer (or failure) applies, so the value
 * picked last stays whatever order the answers come in, and a stored value
 * that loads late never undoes a save made since.
 */
function preference<T extends string>(options: {
  labelKey: string;
  active: ReadonlySignal<T>;
  /** The active value as the select words it. */
  activeText: () => string;
  apply: (value: string) => void | Promise<void>;
  read: () => Promise<string>;
  write: (value: string) => Promise<string>;
}): Preference {
  const { active } = options;
  const selected = signal<string>(active.value);
  const feedback = signal<Feedback | null>(null);
  let saves = 0;
  const apply = async (value: string) => {
    await options.apply(value);
    selected.value = active.value;
  };
  return {
    selected,
    feedback,
    async load() {
      const savesBefore = saves;
      try {
        const stored = await options.read();
        if (saves === savesBefore) {
          await apply(stored);
        }
      } catch (error) {
        console.warn(`Failed to load ${options.labelKey}`, error);
      }
    },
    async save(value) {
      const save = ++saves;
      feedback.value = null;
      selected.value = value;
      try {
        const saved = await options.write(value);
        if (save === saves) {
          await apply(saved);
        }
      } catch (error) {
        if (save !== saves) {
          return;
        }
        selected.value = active.value;
        feedback.value = {
          body: t("settings.preference.save_failed_active", {
            label: t(options.labelKey),
            value: options.activeText(),
          }),
          compact: true,
          detail: errorMessage(error, t("settings.save_failed")),
          tone: "error",
        };
      }
    },
  };
}

export const languagePreference = preference({
  labelKey: "settings.language",
  active: lang,
  activeText: () => (lang.value === "nl" ? "Nederlands" : "English"),
  apply: setLanguage,
  read: async () => (await getSettingsLanguage()).language,
  write: async (value) =>
    (await setSettingsLanguage(normalizeLang(value))).language,
});

export const speedUnitPreference = preference({
  labelKey: "speed.unit",
  active: speedUnit,
  activeText: speedUnitText,
  apply: (value) => {
    speedUnit.value = normalizeSpeedUnit(value);
  },
  read: async () => (await getSettingsSpeedUnit()).speed_unit,
  write: async (value) =>
    (await setSettingsSpeedUnit(normalizeSpeedUnit(value))).speed_unit,
});

function normalizeSpeedUnit(value: string): SpeedUnit {
  return value === "mps" ? "mps" : "kmh";
}

export async function loadPreferences(): Promise<void> {
  await Promise.all([languagePreference.load(), speedUnitPreference.load()]);
}
