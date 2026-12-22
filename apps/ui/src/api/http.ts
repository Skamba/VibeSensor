import type { routes } from "../generated/http_api_contracts";

const DEFAULT_TIMEOUT_MS = 10000;
const WHITESPACE_RE = /\s+/g;
const DEFAULT_TIMEOUT_MESSAGE = "Request timed out.";

function formatBodySnippet(text: string): string {
  const compact = text.trim().replace(WHITESPACE_RE, " ");
  return compact.slice(0, 160);
}

/**
 * A non-2xx answer: `message` is the server's `detail` (else the status line
 * and a body snippet), as every caller shows it; `status` is the HTTP status
 * for callers that react to one (409: already running).
 */
export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

/** Rejects with an `ApiError` when the server refused the request. */
export async function throwIfRefused(response: Response): Promise<void> {
  if (response.ok) {
    return;
  }
  const bodyText = await response.text();
  let message = `${response.status} ${response.statusText}`;
  try {
    const { detail } = JSON.parse(bodyText) ?? {};
    if (detail !== undefined) {
      message = String(detail);
    }
  } catch {
    if (bodyText.trim()) {
      message = `${message}: ${formatBodySnippet(bodyText)}`;
    }
  }
  throw new ApiError(response.status, message);
}

/**
 * A 2xx answer whose JSON body does not parse. `message` keeps the status and
 * a body snippet for the console; the UI words it from the catalog.
 */
export class InvalidResponseError extends Error {
  override name = "InvalidResponseError";
}

/**
 * The request never got an answer: the browser could not reach the server (the
 * phone left the hotspot, the Pi restarted). `message` keeps the browser's own
 * text for the console; the UI words it from the catalog.
 */
export class NetworkError extends Error {
  override name = "NetworkError";
}

/** Fetches `url`; a failure to reach the server rejects with `NetworkError`. */
export async function fetchOrNetworkError(
  url: string,
  init?: RequestInit,
): Promise<Response> {
  try {
    return await fetch(url, init);
  } catch (error) {
    // Our own timeout keeps its error.
    if (error instanceof DOMException || init?.signal?.aborted) {
      throw error;
    }
    throw new NetworkError(
      error instanceof Error ? error.message : String(error),
      { cause: error },
    );
  }
}

/** A server route as "METHOD /path/{param}" (generated from its OpenAPI document). */
type ApiRoute = keyof routes;

type PathParamName<S extends string> =
  S extends `${string}{${infer Name}}${infer Rest}`
    ? Name | PathParamName<Rest>
    : never;

type QueryName<R extends ApiRoute> = routes[R]["query"];

/** One call of `R`: a route with path parameters needs them, and only its query names fit. */
type RouteCall<R extends ApiRoute> = { route: R } & ([
  PathParamName<R>,
] extends [never]
  ? { params?: never }
  : { params: Record<PathParamName<R>, string> }) &
  ([QueryName<R>] extends [never]
    ? { query?: never }
    : { query?: Partial<Record<QueryName<R>, string | number>> });

/** A call of any server route; `route` picks which parameters it takes. */
export type ApiCall = { [R in ApiRoute]: RouteCall<R> }[ApiRoute];

interface ResolvedCall {
  route: ApiRoute;
  params?: Record<string, string>;
  query?: Record<string, string | number | undefined>;
}

function resolveCall(call: ResolvedCall): { method: string; url: string } {
  const [method, template] = call.route.split(" ") as [string, string];
  const path = template.replace(/\{([^}]+)\}/g, (_match, name: string) => {
    const value = call.params?.[name];
    if (value === undefined) {
      throw new Error(`${call.route} needs the path parameter ${name}`);
    }
    return encodeURIComponent(value);
  });
  const query = new URLSearchParams();
  for (const [name, value] of Object.entries(call.query ?? {})) {
    if (value !== undefined) {
      query.append(name, String(value));
    }
  }
  const search = query.toString();
  return { method, url: search ? `${path}?${search}` : path };
}

/** The URL of a GET route, for a link or a download. */
export function apiUrl(
  call: Extract<ApiCall, { route: `GET ${string}` }>,
): string {
  return resolveCall(call).url;
}

/** How to send a call besides its route. */
interface ApiJsonInit {
  /** Sent as the JSON request body. */
  json?: unknown;
  timeoutMs?: number;
}

/** Calls the route and returns its parsed body; `undefined` when it has none. */
export async function apiJson<T = unknown>(
  call: ApiCall & ApiJsonInit,
): Promise<T> {
  const { timeoutMs = DEFAULT_TIMEOUT_MS, json } = call;
  const { method, url } = resolveCall(call);
  const requestInit: RequestInit = { method };
  if (json !== undefined) {
    requestInit.headers = { "Content-Type": "application/json" };
    requestInit.body = JSON.stringify(json);
  }
  const timeoutController = new AbortController();
  const timeoutId = globalThis.setTimeout(
    () =>
      timeoutController.abort(
        new DOMException(DEFAULT_TIMEOUT_MESSAGE, "TimeoutError"),
      ),
    timeoutMs,
  );
  try {
    const response = await fetchOrNetworkError(url, {
      ...requestInit,
      signal: timeoutController.signal,
    });
    await throwIfRefused(response);
    const bodyText = await response.text();
    if (response.status === 204 || !bodyText.trim()) {
      return undefined as T;
    }

    const contentType = response.headers.get("content-type") || "";
    if (!contentType.includes("application/json")) {
      return bodyText as T;
    }

    try {
      return JSON.parse(bodyText) as T;
    } catch {
      const status = `${response.status} ${response.statusText}`;
      throw new InvalidResponseError(
        `Invalid JSON response (${status}): ${formatBodySnippet(bodyText)}`,
      );
    }
  } finally {
    globalThis.clearTimeout(timeoutId);
  }
}
