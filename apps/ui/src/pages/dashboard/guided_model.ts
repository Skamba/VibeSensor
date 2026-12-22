import type { GuidedPhase, RecordingStatusPayload } from "../../api/types";
import type { FuelType } from "../../capabilities";
import { fmt, kmhInUnit, speedUnitText } from "../../format";
import { t } from "../../i18n";

/** Pure view model for the guided test drive on Live. */

/** Speeds the guided test drive names (km/h); shown in the driver's speed unit. */
const GUIDED_SWEEP_FROM_KMH = 50;
const GUIDED_SWEEP_TO_KMH = 120;
const GUIDED_COAST_DROP_KMH = 30;
/**
 * The brake step's firm stops, at speeds an ordinary road allows. The braking
 * rule smears a stop's ends over its +-2.5 s slope window, so a stop counts only
 * when it sheds about 50 km/h at 0.2 g (45 from 0.22 g); from 80 to 20 km/h
 * sheds 60, so a driver who starts at 75 or stops at 25 still counts. It lasts
 * 5-8.5 s at 0.2-0.35 g, and three stops give the brake check ample braking
 * spectra (docs/analysis_pipeline.md).
 */
const GUIDED_BRAKE_FROM_KMH = 80;
const GUIDED_BRAKE_TO_KMH = 20;
const GUIDED_BRAKE_STOPS = 3;
/**
 * The warm-up the guided test asks for before step 1, off the recording.
 * Tires flat-spotted by parking shake at the wheel orders and fade over the
 * first ~20 km (docs/simulator_realism.md "Parking flat spots"); below about
 * 38 km/h that comb can pass for an engine or driveline order
 * (docs/metrics.md).
 */
const GUIDED_WARM_UP_KM = 20;
const GUIDED_WARM_UP_MINUTES = 15;
const GUIDED_WARM_UP_ABOVE_KMH = 40;

/**
 * Sweep, hold, a neutral coast-down, then firm stops for the brake check: the
 * order the driver does them in.
 */
const GUIDED_STEPS: readonly GuidedPhase[] = [
  "sweep",
  "hold",
  "coast_down",
  "brake",
];
/** An EV has no neutral that decouples its motor, so it skips the coast-down. */
const GUIDED_STEPS_EV: readonly GuidedPhase[] = ["sweep", "hold", "brake"];

export interface GuidedStep {
  phase: GuidedPhase;
  label: string;
  title: string;
  instruction: string;
  /** The brake step's firm stops counted so far, once it has started. */
  progress: string | null;
  state: "done" | "current" | "todo";
}

/** The step in progress, for the large card at the top of Live. */
interface GuidedCurrentStep extends GuidedStep {
  /** A glanceable version of the instruction. */
  short: string;
  /** The next step to start, or `null` to finish the guided test. */
  action: { label: string; phase: GuidedPhase | null };
}

export interface GuidedTestModel {
  /**
   * `preview` lists the steps to read while parked; `active` is the guided
   * test of the run being recorded.
   */
  mode: "hidden" | "preview" | "active";
  hint: string;
  finished: boolean;
  steps: GuidedStep[];
  /**
   * The tire warm-up before step 1: how to do it while parked, then, once
   * recording and before Start, the check that it was done before the run
   * began (the whole run is analyzed, so a warm-up inside it would count).
   * `null` once the steps begin, or while recording on a typed-in speed.
   */
  warmUp: string | null;
  /**
   * Starts the guided test, before any step, and confirms the tires are warm;
   * `current.action` moves on from there.
   */
  action: { label: string; phase: GuidedPhase } | null;
  current: GuidedCurrentStep | null;
  disabled: boolean;
  /**
   * With a typed-in speed no step can show in the run (each needs live speed),
   * so this says so in place of offering the guided test; `null` otherwise.
   */
  typedInNote: string | null;
}

function warmUpText(kind: "instruction" | "check"): string {
  return t(`dashboard.guided.warm_up.${kind}`, {
    km: GUIDED_WARM_UP_KM,
    minutes: GUIDED_WARM_UP_MINUTES,
    speed: fmt(kmhInUnit(GUIDED_WARM_UP_ABOVE_KMH), 0),
    unit: speedUnitText(),
  });
}

function guidedText(
  phase: GuidedPhase,
  kind: "instruction" | "short",
  electric: boolean,
): string {
  const speed = (kmh: number) => fmt(kmhInUnit(kmh), 0);
  // Only the sweep (top gear) and the brake step (regen) read differently in an EV.
  const ev = electric && (kind === "instruction" || phase === "sweep");
  return t(`dashboard.guided.${phase}.${kind}${ev ? "_ev" : ""}`, {
    from: speed(GUIDED_SWEEP_FROM_KMH),
    to: speed(GUIDED_SWEEP_TO_KMH),
    drop: speed(GUIDED_COAST_DROP_KMH),
    brakeFrom: speed(GUIDED_BRAKE_FROM_KMH),
    brakeTo: speed(GUIDED_BRAKE_TO_KMH),
    stops: GUIDED_BRAKE_STOPS,
    unit: speedUnitText(),
  });
}

/**
 * How many firm stops the server counted in the brake step, by the analysis's
 * own braking rule (`guided_brake_stops`).
 */
function brakeProgress(stops: number): string {
  const vars = { n: stops, total: GUIDED_BRAKE_STOPS };
  return stops >= GUIDED_BRAKE_STOPS
    ? t("dashboard.guided.brake.progress_done", vars)
    : t("dashboard.guided.brake.progress", vars);
}

/**
 * The optional guided test drive. While parked, Live previews its steps so the
 * driver can read them before setting off. While a run records, the server
 * reports the step in progress, the steps completed so far and the brake
 * step's firm stops, so the guided test survives a page reload mid-run; the
 * step in progress also gets a short card with the Next button at the top of
 * Live. Before step 1 it asks for a tire warm-up off the recording, since
 * parking flat spots fade only over the first ~20 km. An EV drives without
 * top gear or neutral: its steps are the sweep, the hold and the firm stops
 * (docs/user_journeys.md §5.3).
 */
export function guidedTestModel(
  status: RecordingStatusPayload,
  busy: boolean,
  fuelType: FuelType,
  typedInSpeed = false,
): GuidedTestModel {
  const electric = fuelType === "EV";
  const order = electric ? GUIDED_STEPS_EV : GUIDED_STEPS;
  const recording = status.enabled && Boolean(status.run_id);
  const current = recording ? (status.guided_phase ?? null) : null;
  const completed = recording ? (status.guided_phases_completed ?? []) : [];
  const finished =
    current === null && order.every((step) => completed.includes(step));
  const index = current ? order.indexOf(current) : finished ? order.length : -1;
  const title = (phase: GuidedPhase) => t(`dashboard.guided.${phase}.title`);
  const steps = order.map((phase, i) => {
    const state: GuidedStep["state"] =
      i < index ? "done" : i === index ? "current" : "todo";
    return {
      phase,
      label: t("dashboard.guided.step_label", {
        n: i + 1,
        total: order.length,
      }),
      title: title(phase),
      instruction: guidedText(phase, "instruction", electric),
      progress:
        phase === "brake" && state !== "todo"
          ? brakeProgress(status.guided_brake_stops)
          : null,
      state,
    };
  });
  let currentStep: GuidedCurrentStep | null = null;
  if (current !== null && index >= 0) {
    const next = order[index + 1] ?? null;
    currentStep = {
      ...steps[index],
      short: guidedText(current, "short", electric),
      action: {
        label: next
          ? t("dashboard.guided.next", { step: title(next) })
          : t("dashboard.guided.finish"),
        phase: next,
      },
    };
  }
  const action =
    recording && index < 0 && !typedInSpeed
      ? { label: t("dashboard.guided.start"), phase: order[0] }
      : null;
  return {
    mode: recording ? "active" : status.enabled ? "hidden" : "preview",
    hint: t(electric ? "dashboard.guided.hint_ev" : "dashboard.guided.hint"),
    finished,
    steps,
    warmUp: !recording
      ? warmUpText("instruction")
      : action
        ? warmUpText("check")
        : null,
    action,
    current: currentStep,
    disabled: busy,
    typedInNote: typedInSpeed ? t("dashboard.guided.typed_in_note") : null,
  };
}

/**
 * Stopping mid-step ends the guided test with the run, so a tap meant for Next
 * asks first. Without a step in progress, Stop stops straight away.
 */
export function stopConfirmation(model: GuidedTestModel): string | null {
  const step = model.current;
  return step
    ? t("dashboard.guided.confirm_stop", {
        step: step.title,
        label: step.label,
      })
    : null;
}
