import type { AnalysisSettingsRequest } from "../../api/types";
import { defaultAnalysisSettings } from "../../constants";
import { fmt } from "../../format";
import { t } from "../../i18n";
import type { AnalysisTuning } from "../../settings_store";

/** Field specs, formatting, and validation for the analysis settings page. */

export type FieldKey = keyof AnalysisTuning;
export type Drafts = Record<FieldKey, string>;

export interface FieldSpec {
  key: FieldKey;
  inputId: string;
  guidanceId: string;
  labelKey: string;
  /** A higher value needs a confirmation. */
  guidedMax: number;
}

/** A percentage: values outside 0-100 are rejected. */
const MAX = 100;

export const FIELDS: readonly FieldSpec[] = [
  {
    key: "speed_uncertainty_pct",
    inputId: "speedUncertaintyInput",
    guidanceId: "speedUncertaintyGuidance",
    labelKey: "settings.speed_uncertainty",
    guidedMax: 5,
  },
  {
    key: "tire_diameter_uncertainty_pct",
    inputId: "tireDiameterUncertaintyInput",
    guidanceId: "tireDiameterUncertaintyGuidance",
    labelKey: "settings.tire_diameter_uncertainty",
    guidedMax: 5,
  },
  {
    key: "final_drive_uncertainty_pct",
    inputId: "finalDriveUncertaintyInput",
    guidanceId: "finalDriveUncertaintyGuidance",
    labelKey: "settings.final_drive_uncertainty",
    guidedMax: 2,
  },
  {
    key: "gear_uncertainty_pct",
    inputId: "gearUncertaintyInput",
    guidanceId: "gearUncertaintyGuidance",
    labelKey: "settings.gear_slip_uncertainty",
    guidedMax: 4,
  },
];

function roundSetting(value: number): number {
  return Number(value.toFixed(1));
}

/** A setting shown in text, in the UI language ("0.1", nl "0,1"). */
function displayValue(value: number): string {
  const rounded = roundSetting(value);
  return fmt(rounded, Number.isInteger(rounded) ? 0 : 1);
}

/** Each setting as its number input holds it: at most one decimal, "." separator. */
export function draftsFrom(settings: AnalysisTuning): Drafts {
  return Object.fromEntries(
    FIELDS.map(({ key }) => [key, String(roundSetting(settings[key]))]),
  ) as Drafts;
}

export function guidanceLines(
  field: FieldSpec,
): Array<{ label: string; value: string }> {
  return [
    {
      label: t("settings.analysis.recommended_range_label"),
      value: t("settings.analysis.range_value", {
        min: displayValue(0),
        max: displayValue(field.guidedMax),
        unit: "%",
      }),
    },
    {
      label: t("settings.analysis.default_label"),
      value: `${displayValue(defaultAnalysisSettings[field.key])}%`,
    },
  ];
}

export type DraftCheck =
  | { kind: "invalid"; field: FieldKey; message: string }
  | { kind: "risky"; request: AnalysisSettingsRequest; confirmation: string }
  | { kind: "ok"; request: AnalysisSettingsRequest };

/**
 * Rejects empty or out-of-bounds values (first problem wins); values outside
 * the guided range need a confirmation listing each of them.
 */
export function checkDrafts(drafts: Drafts): DraftCheck {
  const values = FIELDS.map((field) => {
    const raw = drafts[field.key].trim();
    return { field, raw, value: Number(raw) };
  });
  const missing = values.find(
    ({ raw, value }) => raw === "" || !Number.isFinite(value),
  );
  if (missing) {
    return {
      kind: "invalid",
      field: missing.field.key,
      message: t("settings.analysis.invalid_number", {
        field: t(missing.field.labelKey),
      }),
    };
  }
  const outOfBounds = values.find(({ value }) => value < 0 || value > MAX);
  if (outOfBounds) {
    const { field, value } = outOfBounds;
    return {
      kind: "invalid",
      field: field.key,
      message: t("settings.analysis.invalid_value", {
        field: t(field.labelKey),
        min: displayValue(0),
        max: displayValue(MAX),
        value: displayValue(value),
        unit: "%",
      }),
    };
  }
  const request: AnalysisSettingsRequest = Object.fromEntries(
    values.map(({ field, value }) => [field.key, value]),
  );
  const risky = values.filter(({ field, value }) => value > field.guidedMax);
  if (risky.length === 0) {
    return { kind: "ok", request };
  }
  const confirmation = [
    t("settings.analysis.risky_confirm_intro"),
    ...risky.map(({ field, value }) =>
      t("settings.analysis.risky_confirm_line", {
        field: t(field.labelKey),
        value: displayValue(value),
        min: displayValue(0),
        max: displayValue(field.guidedMax),
        defaultValue: displayValue(defaultAnalysisSettings[field.key]),
        unit: "%",
      }),
    ),
    "",
    t("settings.analysis.risky_confirm_outro"),
  ].join("\n");
  return { kind: "risky", request, confirmation };
}
