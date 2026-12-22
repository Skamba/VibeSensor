import type { CarRecord } from "../../api/types";
import { type Capabilities, carCapabilities } from "../../capabilities";
import {
  engineLabel,
  hasTireSize,
  type ProvenanceTier,
  provenanceTier,
  savedCarReferences,
} from "../../car_references";
import { fmt } from "../../format";
import { t } from "../../i18n";
import type { CarSelectionState } from "../../settings_store";
import { formatSavedCarTireSummary } from "./tires";
import { estimateNoteKey } from "./wizard_model";

/** Pure view models for the saved-car list and its guidance banner. */

export interface InlineState {
  title: string;
  body: string;
  detail: string | null;
  tone: "default" | "success";
}

export interface CarRow {
  car: CarRecord;
  isActive: boolean;
  isComplete: boolean;
  isHighlighted: boolean;
  detail: string | null;
  metrics: Array<{
    label: string;
    value: string;
    code?: boolean;
    /** The reference's source chip; facts the owner states have none. */
    tier?: ProvenanceTier;
  }>;
  capabilities: Capabilities;
}

/** The banner above the list: just-added feedback or "no active car". */
export function guidance(
  selection: CarSelectionState,
  highlighted: { carName: string } | null,
): InlineState | null {
  if (selection.kind === "loading" || selection.kind === "no_cars") {
    return null;
  }
  if (selection.kind === "active") {
    return highlighted
      ? {
          title: t("settings.car.created_title"),
          body: t("settings.car.created_body", { name: highlighted.carName }),
          detail: t("settings.car.created_detail"),
          tone: "success",
        }
      : null;
  }
  return {
    title: t("settings.car.guidance.no_active_title"),
    body: t("settings.car.guidance.no_active"),
    detail: t("settings.car.guidance.no_active_detail"),
    tone: "default",
  };
}

function ratioText(value: unknown): string {
  return typeof value === "number" && Number.isFinite(value) && value > 0
    ? fmt(value, 2)
    : t("settings.car.value_missing");
}

function rowDetail(car: CarRecord, isComplete: boolean) {
  if (!isComplete) {
    return t(
      car.fuel_type === "EV"
        ? "settings.car.incomplete_detail_ev"
        : "settings.car.incomplete_detail",
    );
  }
  const estimate = estimateNoteKey(
    savedCarReferences(car),
    car.fuel_type ?? null,
  );
  return estimate
    ? `${t(estimate)} ${t("settings.car.confidence.review_detail")}`
    : null;
}

export function carRows(
  cars: readonly CarRecord[],
  activeCarId: string | null,
  highlightedCarId: string | null,
): CarRow[] {
  return cars.map((car) => {
    const isComplete = hasTireSize(car);
    const electric = car.fuel_type === "EV";
    const refs = savedCarReferences(car);
    return {
      car,
      isActive: car.id === activeCarId,
      isComplete,
      isHighlighted: car.id === highlightedCarId,
      detail: rowDetail(car, isComplete),
      metrics: [
        {
          label: t("settings.car.col_tires"),
          value: formatSavedCarTireSummary(
            car.aspects,
            t("settings.car.tires_missing"),
          ),
          code: true,
          tier: provenanceTier(refs.tire),
        },
        {
          // An EV's final drive is its single reduction ratio.
          label: t(
            electric ? "settings.car.col_reduction" : "settings.car.col_drive",
          ),
          value: ratioText(car.aspects?.final_drive_ratio),
          tier: provenanceTier(refs.finalDrive),
        },
        // An EV has one fixed reduction: no top gear to show.
        ...(electric
          ? []
          : [
              {
                label: t("settings.car.col_gear"),
                value: ratioText(car.aspects?.current_gear_ratio),
                tier: provenanceTier(refs.topGear),
              },
            ]),
        {
          label: t("settings.car.col_drive_layout"),
          value: t(
            `settings.car.drive_layout.${car.drive_layout ?? "unknown"}`,
          ),
        },
        // An EV has no combustion engine to name.
        ...(electric
          ? []
          : [
              {
                label: t("settings.car.col_engine"),
                value: car.engine_profile
                  ? engineLabel(car.engine_profile)
                  : t("settings.car.engine.unknown"),
              },
            ]),
      ],
      capabilities: carCapabilities(refs, car.fuel_type ?? null),
    };
  });
}
