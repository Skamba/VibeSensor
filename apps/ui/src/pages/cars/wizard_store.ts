import { batch, computed, type Signal, signal } from "@preact/signals";

import {
  getCarLibraryBrands,
  getCarLibraryModels,
} from "../../api/car_library";
import type {
  CarLibraryGearbox,
  CarLibraryModel,
  CarLibraryTireOption,
  CarLibraryVariant,
} from "../../api/types";
import type { FuelType } from "../../capabilities";
import { carSettings } from "../../settings_store";
import { createAndActivateCar, saveCarEdits } from "./cars_store";
import {
  carRequest,
  type DriveLayout,
  EMPTY_MANUAL_INPUTS,
  type EngineChoice,
  editRequest,
  editTarget,
  firstInvalidField,
  gearboxOptions,
  INITIAL_WIZARD_STATE,
  type ManualField,
  type ManualInputs,
  parseTireSize,
  type RatioField,
  ratioInputsFromGearbox,
  SPECS_STEP,
  tireInputsFromOption,
  tireOptionForInputs,
  tireOptions,
  tireSizeFromInputs,
  type WizardState,
} from "./wizard_model";

export type FocusTarget =
  | "brand-option"
  | "close"
  | "custom-brand"
  | "custom-model"
  | "finish"
  | "gearbox-option"
  | "model-option"
  | "spec-selection"
  | "tire-size"
  | "variant-option"
  | ManualField;

/** A brand or model list read from the car library. */
export interface LibraryOptions<T> {
  status: "loading" | "error" | "ready";
  options: readonly T[];
}

const NOTHING_LISTED: LibraryOptions<never> = { status: "ready", options: [] };

/** Model label used when manual specs are chosen before any model was named. */
const MANUAL_FALLBACK_MODEL = "Custom";

export const isOpen = signal(false);
export const wizard = signal<WizardState>(INITIAL_WIZARD_STATE);
export const manualInputs = signal<ManualInputs>(EMPTY_MANUAL_INPUTS);
export const brandOptions = signal<LibraryOptions<string>>(NOTHING_LISTED);
export const modelOptions =
  signal<LibraryOptions<CarLibraryModel>>(NOTHING_LISTED);
/** What the user typed to narrow the brand or model list; empty for each new list. */
export const listFilter = signal("");
/**
 * The sidewall-style size the user typed, with the size the three tire fields
 * held right after. The field shows that text while the fields still hold that
 * size; once a tire pick, a prefill or a field edit changes them, it shows theirs.
 */
const tireSizeDraft = signal<{ text: string; size: string } | null>(null);
export const tireSizeText = computed(() => {
  const size = tireSizeFromInputs(manualInputs.value);
  const draft = tireSizeDraft.value;
  return draft?.size === size ? draft.text : size;
});
export const tireSizeUnreadable = computed(() => {
  const text = tireSizeText.value;
  return Boolean(text.trim()) && parseTireSize(text) === null;
});
/** What to focus; each request is a new object, so a repeat focuses again. */
export const focusRequest = signal<{ target: FocusTarget } | null>(null);

function focus(target: FocusTarget): void {
  focusRequest.value = { target };
}

function update(patch: Partial<WizardState>): void {
  wizard.value = { ...wizard.value, ...patch };
}

function resetSpecsForm(inputs: ManualInputs): void {
  manualInputs.value = inputs;
  tireSizeDraft.value = null;
}

const NO_PICKS = {
  selectedVariant: null,
  selectedGearbox: null,
  selectedTire: null,
};

/**
 * Moves on with a choice. The specs start over: values prefilled for another
 * car must not be saved as the user's.
 */
async function choose(patch: Partial<WizardState>): Promise<void> {
  batch(() => {
    update({ ...NO_PICKS, ...patch });
    resetSpecsForm(EMPTY_MANUAL_INPUTS);
  });
  await loadCurrentStep();
}

// Each load belongs to one wizard step; closing or moving on invalidates it.
let loadGeneration = 0;

async function loadLibrary<T>(
  kind: "brand" | "model",
  list: Signal<LibraryOptions<T>>,
  load: () => Promise<readonly T[]>,
): Promise<void> {
  const generation = loadGeneration;
  batch(() => {
    listFilter.value = "";
    list.value = { status: "loading", options: [] };
  });
  let loaded: LibraryOptions<T>;
  try {
    loaded = { status: "ready", options: await load() };
  } catch {
    loaded = { status: "error", options: [] };
  }
  if (generation === loadGeneration) {
    list.value = loaded;
    focus(loaded.status === "ready" ? `${kind}-option` : `custom-${kind}`);
  }
}

/** The wheels stay the user's pick; an only gearbox is prefilled. */
function startSpecs(): void {
  const tires = tireOptions(wizard.value);
  const gearboxes = gearboxOptions(wizard.value);
  if (gearboxes.length === 1) {
    pickGearbox(gearboxes[0]);
  }
  focus(
    tires.length
      ? "spec-selection"
      : gearboxes.length
        ? "gearbox-option"
        : "tire-size",
  );
}

/** Loads whatever the current step needs from the car library. */
export async function loadCurrentStep(): Promise<void> {
  loadGeneration += 1;
  const { step, brand, brandNotInLibrary, selectedModel } = wizard.value;
  if (step === 0) {
    await loadLibrary(
      "brand",
      brandOptions,
      async () => (await getCarLibraryBrands()).brands ?? [],
    );
  } else if (step === 1 && brandNotInLibrary) {
    modelOptions.value = NOTHING_LISTED;
    focus("custom-model");
  } else if (step === 1) {
    await loadLibrary(
      "model",
      modelOptions,
      async () => (await getCarLibraryModels(brand)).models ?? [],
    );
  } else if (step === 2 && selectedModel?.variants?.length) {
    focus("variant-option");
  } else {
    update({ step: SPECS_STEP });
    startSpecs();
  }
}

export async function openWizard(): Promise<void> {
  batch(() => {
    wizard.value = INITIAL_WIZARD_STATE;
    resetSpecsForm(EMPTY_MANUAL_INPUTS);
    isOpen.value = true;
  });
  focus("close");
  await loadCurrentStep();
}

/** Opens a saved car's specs, prefilled with its values and their sources. */
export function openEditor(carId: string): void {
  const car = carSettings.cars.value.find((entry) => entry.id === carId);
  if (!car) {
    return;
  }
  loadGeneration += 1;
  const { target, inputs } = editTarget(car);
  batch(() => {
    wizard.value = {
      ...INITIAL_WIZARD_STATE,
      step: SPECS_STEP,
      editing: target,
    };
    resetSpecsForm(inputs);
    isOpen.value = true;
  });
  focus("tire-size");
}

export function closeWizard(): void {
  loadGeneration += 1;
  isOpen.value = false;
}

export async function goBack(): Promise<void> {
  const state = wizard.value;
  if (state.step === 0) {
    return;
  }
  // Skip steps whose prerequisites were never chosen (no variants, or the
  // manual fallback skipped the library before a brand was picked).
  let previous = state.step - 1;
  if (previous === 2 && !state.selectedModel?.variants?.length) previous = 1;
  if (previous === 1 && !state.brand) previous = 0;
  update({
    step: previous,
    brandNotInLibrary: previous !== 0 && state.brandNotInLibrary,
  });
  await loadCurrentStep();
}

export async function selectBrand(
  brand: string,
  inLibrary = true,
): Promise<void> {
  await choose({
    ...INITIAL_WIZARD_STATE,
    brand,
    brandNotInLibrary: !inLibrary,
    step: 1,
  });
}

export async function selectModel(model: CarLibraryModel): Promise<void> {
  await choose({ selectedModel: model, model: model.model, step: 2 });
}

export async function selectVariant(variant: CarLibraryVariant): Promise<void> {
  await choose({ selectedVariant: variant, step: SPECS_STEP });
}

export function selectTire(tire: CarLibraryTireOption): void {
  batch(() => {
    update({ selectedTire: tire });
    manualInputs.value = tireInputsFromOption(tire, manualInputs.value);
  });
}

function pickGearbox(gearbox: CarLibraryGearbox): void {
  batch(() => {
    update({ selectedGearbox: gearbox });
    manualInputs.value = ratioInputsFromGearbox(gearbox, manualInputs.value);
  });
}

export function selectGearbox(gearbox: CarLibraryGearbox): void {
  pickGearbox(gearbox);
  focus("finish");
}

function libraryMatch(options: readonly string[], text: string): string | null {
  const wanted = text.toLowerCase();
  return options.find((option) => option.toLowerCase() === wanted) ?? null;
}

/** Custom text entries must be non-blank; blank entries refocus the input. */
export async function submitCustom(
  kind: "brand" | "model",
  value: string,
): Promise<void> {
  const trimmed = value.trim();
  if (!trimmed) {
    focus(`custom-${kind}`);
    return;
  }
  if (kind === "brand") {
    const { status, options } = brandOptions.value;
    const known = libraryMatch(options, trimmed);
    // Only a loaded brand list proves the library has no data for this brand.
    await selectBrand(known ?? trimmed, known !== null || status !== "ready");
  } else {
    await continueWithManualSpecs(trimmed);
  }
}

/** Leaves the library and finishes with manual specs on the specs step. */
export async function continueWithManualSpecs(
  model = wizard.value.model || MANUAL_FALLBACK_MODEL,
) {
  await choose({ model, selectedModel: null, step: SPECS_STEP });
}

/** Typed specs; the highlighted library tire follows the tire fields' size. */
function setTypedInputs(inputs: ManualInputs): void {
  batch(() => {
    manualInputs.value = inputs;
    const picked = wizard.value.selectedTire;
    const tire = tireOptionForInputs(tireOptions(wizard.value), picked, inputs);
    if (tire !== picked) {
      update({ selectedTire: tire });
    }
  });
}

export function editManualInput(field: ManualField, value: string): void {
  setTypedInputs({ ...manualInputs.value, [field]: value });
}

/**
 * The powertrain where the library does not say. An EV has no gearbox ratio,
 * so its (hidden) top gear is cleared rather than saved unseen.
 */
export function selectPowertrain(fuelType: FuelType): void {
  batch(() => {
    update({ fuelType });
    if (fuelType === "EV") {
      editManualInput("topGear", "");
    }
  });
}

/** The drive layout where the library does not say; `null` is "don't know". */
export function selectDriveLayout(driveLayout: DriveLayout): void {
  update({ driveLayout });
}

/** The engine where the library does not say; `null` is "not sure". */
export function selectEngine(engine: EngineChoice): void {
  update({ engine });
}

/** "I don't know": the ratio stays unknown and its check shows "couldn't test". */
export function clearRatio(field: RatioField): void {
  editManualInput(field, "");
}

/**
 * A size typed as on the sidewall ("225/45 R18") fills the three tire fields;
 * clearing it clears them.
 */
export function editTireSize(text: string): void {
  const parsed =
    parseTireSize(text) ??
    (text.trim() ? null : { tireWidth: "", tireAspect: "", rim: "" });
  batch(() => {
    if (parsed) {
      setTypedInputs({ ...manualInputs.value, ...parsed });
    }
    tireSizeDraft.value = {
      text,
      size: tireSizeFromInputs(manualInputs.value),
    };
  });
}

export async function finishWizard(): Promise<void> {
  const state = wizard.value;
  const inputs = manualInputs.value;
  const invalid = firstInvalidField(inputs);
  if (invalid) {
    focus(invalid);
    return;
  }
  let saved = true;
  if (!state.editing) {
    saved = await createAndActivateCar(carRequest(state, inputs));
  } else {
    const { aspects, ...facts } = editRequest(state, state.editing, inputs);
    if (
      Object.keys(aspects ?? {}).length > 0 ||
      Object.values(facts).some(Boolean)
    ) {
      saved = await saveCarEdits(state.editing.car.id, { aspects, ...facts });
    }
  }
  if (saved) {
    closeWizard();
  } else {
    focus("finish");
  }
}
