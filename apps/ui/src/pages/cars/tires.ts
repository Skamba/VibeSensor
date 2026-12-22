/** Tire-size formatting and library tire setup aspects. */

import type { CarLibraryTireOption, CarUpsertRequest } from "../../api/types";
import { isPositiveNumber } from "../../car_references";
import { fmt } from "../../format";
import { t } from "../../i18n";

interface TireDimensions {
  width_mm: number;
  aspect_pct: number;
  rim_in: number;
}

type AspectsRecord = Record<string, number | string | null | undefined>;

export function formatRim(rimIn: number): string {
  return fmt(rimIn, Number.isInteger(rimIn) ? 0 : 1);
}

export function tireOptionFront(option: CarLibraryTireOption): TireDimensions {
  return (
    option.front ?? {
      width_mm: option.tire_width_mm,
      aspect_pct: option.tire_aspect_pct,
      rim_in: option.rim_in,
    }
  );
}

function sameSize(a: TireDimensions, b: TireDimensions): boolean {
  return (
    a.width_mm === b.width_mm &&
    a.aspect_pct === b.aspect_pct &&
    a.rim_in === b.rim_in
  );
}

function formatTireSize(size: TireDimensions): string {
  return `${fmt(size.width_mm, 0)}/${fmt(size.aspect_pct, 0)}R${formatRim(size.rim_in)}`;
}

/** One size, or both when the car is staggered. */
function formatTireSetup(front: TireDimensions, rear: TireDimensions): string {
  return sameSize(front, rear)
    ? formatTireSize(front)
    : t("settings.car.tires_staggered", {
        front: formatTireSize(front),
        rear: formatTireSize(rear),
      });
}

export function formatCarLibraryTireOption(
  option: CarLibraryTireOption,
): string {
  const front = tireOptionFront(option);
  return formatTireSetup(front, option.rear ?? front);
}

function tireFromAspects(
  aspects: AspectsRecord,
  prefix: "" | "front_" | "rear_",
): TireDimensions | null {
  const width = aspects[`${prefix}tire_width_mm`];
  const aspect = aspects[`${prefix}tire_aspect_pct`];
  const rim = aspects[`${prefix}rim_in`];
  return isPositiveNumber(width) &&
    isPositiveNumber(aspect) &&
    isPositiveNumber(rim)
    ? { width_mm: width, aspect_pct: aspect, rim_in: rim }
    : null;
}

export function formatSavedCarTireSummary(
  aspects: AspectsRecord | null | undefined,
  missingText: string,
): string {
  const front =
    aspects &&
    (tireFromAspects(aspects, "front_") ?? tireFromAspects(aspects, ""));
  return front
    ? formatTireSetup(front, tireFromAspects(aspects, "rear_") ?? front)
    : missingText;
}

export function tireSetupAspectsFromOption(
  option: CarLibraryTireOption,
): NonNullable<CarUpsertRequest["aspects"]> {
  const front = tireOptionFront(option);
  const rear = option.rear ?? front;
  const aspects = {
    rim_in: option.rim_in,
    tire_aspect_pct: option.tire_aspect_pct,
    tire_width_mm: option.tire_width_mm,
  };
  if (sameSize(front, rear) && option.default_axle_for_speed === "rear") {
    return aspects;
  }
  return {
    ...aspects,
    front_tire_width_mm: front.width_mm,
    front_tire_aspect_pct: front.aspect_pct,
    front_rim_in: front.rim_in,
    rear_tire_width_mm: rear.width_mm,
    rear_tire_aspect_pct: rear.aspect_pct,
    rear_rim_in: rear.rim_in,
    default_axle_for_speed: option.default_axle_for_speed,
  };
}
