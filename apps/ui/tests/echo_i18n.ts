import { afterEach } from "vitest";

/**
 * The i18n module with `t` echoing its key and variables, for specs about
 * which text a model picks rather than its wording:
 *
 *   vi.mock("../src/i18n", async (original) =>
 *     (await import("./echo_i18n")).withEchoT(await original()),
 *   );
 *
 * `useCatalog(language)` shows the real wording for the rest of a test.
 */
type I18n = typeof import("../src/i18n");

let i18n: I18n | null = null;
let echoing = true;

const UNITS: Record<string, string> = {
  "speed.unit.kmh": "km/h",
  "speed.unit.mps": "m/s",
};

function echoT(key: string, vars?: Record<string, unknown>): string {
  return vars && Object.keys(vars).length
    ? `${key}:${JSON.stringify(vars)}`
    : (UNITS[key] ?? key);
}

export function withEchoT(original: unknown): I18n {
  const real = original as I18n;
  i18n = real;
  afterEach(async () => {
    await real.setLanguage("en");
    echoing = true;
  });
  return {
    ...real,
    t: (key, vars) => (echoing ? echoT(key, vars) : real.t(key, vars)),
  };
}

export async function useCatalog(language: "en" | "nl"): Promise<void> {
  await i18n?.setLanguage(language);
  echoing = false;
}
