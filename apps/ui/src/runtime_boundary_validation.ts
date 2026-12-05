import * as v from "valibot";

type IssuePathItem = { key?: unknown };

function formatIssuePath(
  path: ReadonlyArray<IssuePathItem> | undefined,
): string {
  if (!path || path.length === 0) {
    return "/";
  }

  const segments: string[] = [];
  for (const item of path) {
    if (item.key === undefined) {
      continue;
    }
    segments.push(String(item.key));
  }
  return segments.length > 0 ? `/${segments.join("/")}` : "/";
}

/**
 * A server payload a boundary validator refused. The message is developer
 * detail (boundary, field path, valibot issue) in English: log it, and show
 * the user catalog text instead.
 */
export class RuntimeBoundaryError extends Error {
  override name = "RuntimeBoundaryError";
}

export function parseRuntimeBoundary<T>(options: {
  boundary: string;
  payload: unknown;
  schema: v.GenericSchema<T>;
}): T {
  if (v.is(options.schema, options.payload)) {
    // These boundary schemas assert shape only; keep original object identity for hot paths.
    return options.payload as T;
  }
  const result = v.safeParse(options.schema, options.payload);
  if (result.success) {
    return options.payload as T;
  }
  const issue = result.issues[0];
  throw new RuntimeBoundaryError(
    `Invalid ${options.boundary}: ${formatIssuePath(issue?.path)} ${issue?.message ?? "is invalid"}`,
  );
}

/**
 * `true` when *TSchema* accepts every value its contract type *TContract* allows.
 * `schema satisfies v.GenericSchema<T>` proves only the converse (what the
 * validator accepts fits `T`); together they keep a validator from refusing a
 * value the server may send, such as a new enum member after `make sync-contracts`.
 * Use as `void (true satisfies AcceptsEveryContractValue<typeof schema, T>)`.
 */
export type AcceptsEveryContractValue<
  TSchema extends v.GenericSchema,
  TContract,
> = [TContract] extends [v.InferInput<TSchema>] ? true : false;
