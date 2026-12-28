import type { ApiErrorBody } from "./types";

const API_ROOT = "/api/v1";

/** A failed request: the API's error model, or a network failure without a trace id. */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly traceId: string | null;
  /** What the error is about, such as the names of fields; its keys depend on the code. */
  readonly details: Record<string, unknown>;

  constructor(
    status: number,
    code: string,
    message: string,
    traceId: string | null,
    details: Record<string, unknown> = {},
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.traceId = traceId;
    this.details = details;
  }
}

type QueryValue = string | number | boolean | readonly string[] | null | undefined;

export function buildUrl(path: string, query: Record<string, QueryValue> = {}): string {
  const params = new URLSearchParams();
  for (const [name, value] of Object.entries(query)) {
    // A list repeats the parameter, as the API reads it; an empty one is left out.
    if (Array.isArray(value)) for (const item of value) params.append(name, String(item));
    else if (value !== null && value !== undefined && value !== "") params.set(name, String(value));
  }
  const text = params.toString();
  return `${API_ROOT}${path}${text ? `?${text}` : ""}`;
}

function isErrorBody(body: unknown): body is ApiErrorBody {
  return (
    typeof body === "object" &&
    body !== null &&
    "code" in body &&
    "message" in body &&
    "trace_id" in body
  );
}

async function request<T>(url: string, init: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(url, init);
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError(0, "network", "The API does not answer. Start it with `make run`.", null);
  }
  const body: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    if (isErrorBody(body)) {
      throw new ApiError(
        response.status,
        body.code,
        body.message,
        body.trace_id,
        body.details ?? {},
      );
    }
    // The dev proxy answers 500 without a body when the API is down.
    throw new ApiError(
      response.status,
      "bad_gateway",
      "The API does not answer. Start it with `make run`.",
      response.headers.get("X-Trace-Id"),
    );
  }
  return body as T;
}

export function apiGet<T>(
  path: string,
  query?: Record<string, QueryValue>,
  signal?: AbortSignal,
): Promise<T> {
  return request<T>(buildUrl(path, query), signal ? { signal } : {});
}

export function apiPost<T>(
  path: string,
  payload: unknown,
  query?: Record<string, QueryValue>,
  signal?: AbortSignal,
): Promise<T> {
  return request<T>(buildUrl(path, query), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    ...(signal ? { signal } : {}),
  });
}

/** Sends one file. The browser writes the Content-Type itself, because it holds the boundary. */
export function apiUpload<T>(path: string, file: File, signal?: AbortSignal): Promise<T> {
  const body = new FormData();
  body.append("file", file);
  return request<T>(buildUrl(path), { method: "POST", body, ...(signal ? { signal } : {}) });
}

export function apiPatch<T>(
  path: string,
  payload: unknown,
  query?: Record<string, QueryValue>,
): Promise<T> {
  return request<T>(buildUrl(path, query), {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

/** Answers 204 without a body. */
export async function apiDelete(path: string, query?: Record<string, QueryValue>): Promise<void> {
  await request<unknown>(buildUrl(path, query), { method: "DELETE" });
}

export const hasCode = (error: unknown, ...codes: string[]): boolean =>
  error instanceof ApiError && codes.includes(error.code);

/** The scenario of the request is not there (any more). */
export const isUnknownScenario = (error: unknown): boolean =>
  error instanceof ApiError && error.status === 404 && error.code === "unknown_scenario";

/** A small valid file to try the upload with; a plain link, so the browser saves it. */
export const SAMPLE_URL = buildUrl("/ingest/sample");

/** Leads to a provider and from there back to `next`; the browser goes there itself. */
export const oauthStartUrl = (provider: string, next: string): string =>
  buildUrl(`/auth/oauth/${encodeURIComponent(provider)}/start`, { next });

/** Path of the explanation of a number; the key contains `:`, `@` and `%`, so it is encoded. */
export function explainPath(key: string): string {
  return `/lineage/explain/${encodeURIComponent(key)}`;
}
