import type { routes } from "../generated/http_api_contracts";

const DEFAULT_TIMEOUT_MS = 10000;
const WHITESPACE_RE = /\s+/g;
const DEFAULT_TIMEOUT_MESSAGE = "Request timed out.";

function composeSignal(
  timeoutSignal: AbortSignal,
  externalSignal?: AbortSignal,
): AbortSignal {
  if (!externalSignal) return timeoutSignal;
  return AbortSignal.any([timeoutSignal, externalSignal]);
}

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
    // An abort (a timeout or a caller's cancel) keeps its own error.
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
export type ApiRoute = keyof routes;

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

export interface ApiJsonResponse<T> {
  status: number;
  body: T | undefined;
}

/** How to send a call besides its route: a JSON body, a timeout, a cancel signal. */
interface ApiJsonInit {
  /** Sent as the JSON request body. */
  json?: unknown;
  timeoutMs?: number;
  signal?: AbortSignal;
}

/** Calls the route and returns its status and parsed body. */
export async function apiJsonResponse<T = unknown>(
  call: ApiCall & ApiJsonInit,
): Promise<ApiJsonResponse<T>> {
  const { timeoutMs = DEFAULT_TIMEOUT_MS, signal: externalSignal, json } = call;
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
  const signal = composeSignal(
    timeoutController.signal,
    externalSignal ?? undefined,
  );
  try {
    const response = await fetchOrNetworkError(url, {
      ...requestInit,
      signal,
    });
    const bodyText = await response.text();
    if (!response.ok) {
      let detail = `${response.status} ${response.statusText}`;
      try {
        const payload = bodyText ? JSON.parse(bodyText) : null;
        if (
          payload &&
          typeof payload === "object" &&
          typeof payload.detail !== "undefined"
        ) {
          detail = String(payload.detail);
        }
      } catch {
        if (bodyText.trim())
          detail = `${detail}: ${formatBodySnippet(bodyText)}`;
      }
      throw new ApiError(response.status, detail);
    }
    if (response.status === 204 || !bodyText.trim()) {
      return { status: response.status, body: undefined };
    }

    const contentType = response.headers.get("content-type") || "";
    if (!contentType.includes("application/json")) {
      return { status: response.status, body: bodyText as T };
    }

    try {
      return { status: response.status, body: JSON.parse(bodyText) as T };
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

/** Calls the route and returns its parsed body. */
export async function apiJson<T = unknown>(
  call: ApiCall & ApiJsonInit,
): Promise<T> {
  const response = await apiJsonResponse<T>(call);
  return response.body as T;
}
