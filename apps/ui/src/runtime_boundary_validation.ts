import * as v from "valibot";

/**
 * A server payload the UI refused. The message is developer detail (boundary,
 * field path, valibot issue) in English: log it, and show the user catalog
 * text instead.
 */
export class RuntimeBoundaryError extends Error {
  override name = "RuntimeBoundaryError";
}

/**
 * Returns a parser of unknown payloads into the contract type `T`. `schema`
 * states the fields the UI reads. It must accept every value the contract
 * allows, or the call does not compile: a new enum member after
 * `make sync-contracts` shows up here instead of as a refused payload.
 */
export function contractParser<T>() {
  return <S extends v.GenericSchema>(
    boundary: string,
    schema: [T] extends [v.InferInput<S>] ? S : never,
  ) =>
    (payload: unknown): T => {
      const result = v.safeParse(schema, payload, { abortEarly: true });
      if (result.success) {
        // The payload itself, not valibot's copy: nothing is transformed.
        return payload as T;
      }
      const [issue] = result.issues;
      throw new RuntimeBoundaryError(
        `Invalid ${boundary}: /${(v.getDotPath(issue) ?? "").replaceAll(".", "/")} ${issue.message}`,
      );
    };
}
