/**
 * The i18n module with `t` echoing its key and variables, for specs about
 * which text a model picks rather than its wording:
 *
 *   vi.mock("../src/i18n", async (original) =>
 *     (await import("./echo_i18n")).withEchoT(await original()),
 *   );
 */
export function echoT(key: string, vars?: Record<string, unknown>): string {
  return vars && Object.keys(vars).length
    ? `${key}:${JSON.stringify(vars)}`
    : key;
}

export function withEchoT(i18n: unknown): object {
  return { ...(i18n as object), t: echoT };
}
