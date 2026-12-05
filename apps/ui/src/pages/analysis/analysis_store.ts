import { batch, computed, effect, signal } from "@preact/signals";

import { getAnalysisSettings, setAnalysisSettings } from "../../api/settings";
import type {
  AnalysisSettingsPayload,
  AnalysisSettingsRequest,
} from "../../api/types";
import {
  errorMessage,
  onViewEnter,
  requestConfirmation,
  showError,
} from "../../app_store";
import type { Feedback } from "../../components/feedback";
import { lang, t } from "../../i18n";
import { activeCar, analysisTuning, carSelection } from "../../settings_store";
import {
  defaultAnalysisTuningSettings,
  mergeAnalysisTuningSettings,
} from "../../vehicle_settings";
import {
  checkDrafts,
  type Drafts,
  draftsFrom,
  type FieldKey,
} from "./analysis_model";

export const drafts = signal<Drafts>(draftsFrom(analysisTuning.value));
export const fieldErrors = signal<Partial<Record<FieldKey, string>>>({});
export const saveFeedback = signal<Feedback | null>(null);
/**
 * Why the saved tuning could not be loaded, or `null`. The Analysis tab shows
 * it (and hides the form, so defaults are never saved over the car's tuning);
 * the rest of Settings stays usable.
 */
export const loadFailure = signal<string | null>(null);
/** Bumped to open the guidance disclosure. */
export const guidanceRequest = signal(0);
export const focusRequest = signal<{ field: FieldKey; seq: number } | null>(
  null,
);
export const hasActiveCar = computed(
  () => carSelection.value.kind === "active",
);
export const carsLoading = computed(
  () => carSelection.value.kind === "loading",
);

function resetDrafts(): void {
  batch(() => {
    drafts.value = draftsFrom(analysisTuning.peek());
    fieldErrors.value = {};
    saveFeedback.value = null;
  });
}

const activeCarId = computed(() => activeCar.value?.id ?? null);

// Switching car or language starts from the saved values again.
effect(() => {
  activeCarId.value;
  lang.value;
  resetDrafts();
});

function apply(payload: AnalysisSettingsPayload): void {
  analysisTuning.value = mergeAnalysisTuningSettings(
    analysisTuning.peek(),
    payload,
  );
  resetDrafts();
}

/** Bumped by every load and car switch: only the latest load applies. */
let analysisRequest = 0;
/** Settings were asked for once, so a car switch must load them again. */
let requested = false;
let loaded = false;

/** Loads the active car's tuning (the server words it per active car). */
async function loadAnalysis(): Promise<void> {
  requested = true;
  const request = ++analysisRequest;
  try {
    const payload = await getAnalysisSettings();
    if (request === analysisRequest) {
      apply(payload);
      loadFailure.value = null;
    }
  } catch (error) {
    if (request === analysisRequest) {
      loadFailure.value = errorMessage(error, t("status.view_load_failed"));
    }
    throw error;
  }
}

/**
 * Loads the tuning once per Settings visit until it succeeds. A failure never
 * rejects: Settings still opens (Update and ESP Flash must stay reachable) and
 * the Analysis tab shows `loadFailure` with a retry.
 */
export async function retryLoad(): Promise<void> {
  if (loaded) {
    return;
  }
  try {
    await loadAnalysis();
    loaded = true;
  } catch {
    // `loadFailure` holds the reason; the next visit or a retry tries again.
  }
}

onViewEnter("settingsView", retryLoad);

// Another active car has its own tuning: what is shown (and would be saved)
// must be that car's, never the previous one's.
let seenCarId = activeCarId.peek();
effect(() => {
  const carId = activeCarId.value;
  if (carId === seenCarId) {
    return;
  }
  seenCarId = carId;
  analysisRequest += 1;
  if (requested) {
    loadAnalysis().catch((error: unknown) => {
      // The next visit to Settings tries again.
      loaded = false;
      showError(errorMessage(error, t("status.view_load_failed")));
    });
  }
});

export function editField(field: FieldKey, value: string): void {
  batch(() => {
    drafts.value = { ...drafts.value, [field]: value };
    const { [field]: _cleared, ...others } = fieldErrors.value;
    fieldErrors.value = others;
    saveFeedback.value = null;
  });
}

let mutationInFlight = false;

async function persist(request: AnalysisSettingsRequest): Promise<void> {
  try {
    apply(await setAnalysisSettings(request));
  } catch (error) {
    const message = errorMessage(error, t("settings.save_failed"));
    batch(() => {
      guidanceRequest.value += 1;
      saveFeedback.value = {
        tone: "error",
        title: t("settings.analysis.save_failed_title"),
        body: message,
        detail: t("settings.analysis.save_failed_detail"),
      };
    });
    showError(message);
  }
}

export async function saveAnalysis(): Promise<void> {
  if (mutationInFlight || !hasActiveCar.value) {
    return;
  }
  batch(() => {
    fieldErrors.value = {};
    saveFeedback.value = null;
  });
  const check = checkDrafts(drafts.value, t);
  if (check.kind === "invalid") {
    batch(() => {
      fieldErrors.value = { [check.field]: check.message };
      focusRequest.value = {
        field: check.field,
        seq: (focusRequest.peek()?.seq ?? 0) + 1,
      };
      guidanceRequest.value += 1;
    });
    return;
  }
  mutationInFlight = true;
  try {
    if (
      check.kind === "risky" &&
      !(await requestConfirmation(check.confirmation))
    ) {
      return;
    }
    await persist(check.request);
  } finally {
    mutationInFlight = false;
  }
}

export async function resetAnalysis(): Promise<void> {
  if (mutationInFlight || !hasActiveCar.value) {
    return;
  }
  mutationInFlight = true;
  try {
    if (!(await requestConfirmation(t("settings.analysis.reset_confirm")))) {
      return;
    }
    batch(() => {
      fieldErrors.value = {};
      saveFeedback.value = null;
    });
    await persist({ ...defaultAnalysisTuningSettings });
  } finally {
    mutationInFlight = false;
  }
}
