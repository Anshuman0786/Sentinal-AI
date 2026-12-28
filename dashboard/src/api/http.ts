/**
 * HTTP client for the SentinelAI API.
 *
 * The browser authenticates with an HttpOnly session cookie; unsafe requests
 * echo the CSRF token from the readable `sentinel_csrf` cookie. No credential
 * is ever stored in localStorage.
 */
const API_BASE = (import.meta.env.VITE_API_BASE_URL || "") + "/api/v1";

export class ApiError extends Error {
  status: number;
  fieldErrors: Array<{ field: string; message: string }>;

  constructor(status: number, message: string, fieldErrors: Array<{ field: string; message: string }> = []) {
    super(message);
    this.status = status;
    this.fieldErrors = fieldErrors;
  }
}

type Params = Record<string, string | number | boolean | null | undefined>;
let onUnauthorized: (() => void) | null = null;

/** Registered by the auth provider so an expired session returns the user to sign-in. */
export function setUnauthorizedHandler(handler: (() => void) | null): void {
  onUnauthorized = handler;
}

function csrfToken(): string {
  const match = document.cookie.match(/(?:^|;\s*)sentinel_csrf=([^;]+)/);
  return match ? decodeURIComponent(match[1]) : "";
}

export function buildUrl(path: string, params?: Params): string {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params ?? {})) {
    if (value !== undefined && value !== null && value !== "") query.set(key, String(value));
  }
  const qs = query.toString();
  return `${API_BASE}${path}${qs ? `?${qs}` : ""}`;
}

async function request<T>(method: string, path: string, opts: { params?: Params; body?: unknown; signal?: AbortSignal } = {}): Promise<T> {
  const headers: Record<string, string> = {};
  if (opts.body !== undefined) headers["Content-Type"] = "application/json";
  if (method !== "GET") headers["X-CSRF-Token"] = csrfToken();

  let response: Response;
  try {
    response = await fetch(buildUrl(path, opts.params), {
      method,
      headers,
      credentials: "include",
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
      signal: opts.signal,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") throw err;
    throw new ApiError(0, "Cannot reach the SentinelAI API. Check your connection and that the service is running.");
  }

  if (response.status === 204) return undefined as T;
  let payload: unknown = null;
  try {
    payload = await response.json();
  } catch {
    // Non-JSON body (for example a proxy error page).
  }
  if (!response.ok) {
    const body = (payload ?? {}) as { detail?: unknown; errors?: Array<{ field: string; message: string }> };
    const message = typeof body.detail === "string" ? body.detail : `Request failed (${response.status})`;
    if (response.status === 401 && !path.startsWith("/auth/")) onUnauthorized?.();
    throw new ApiError(response.status, message, body.errors ?? []);
  }
  return payload as T;
}

export const api = {
  get: <T>(path: string, params?: Params, signal?: AbortSignal) => request<T>("GET", path, { params, signal }),
  post: <T>(path: string, body?: unknown, params?: Params) => request<T>("POST", path, { body: body ?? {}, params }),
  put: <T>(path: string, body: unknown) => request<T>("PUT", path, { body }),
  patch: <T>(path: string, body?: unknown, params?: Params) => request<T>("PATCH", path, { body: body ?? {}, params }),
  delete: <T>(path: string, params?: Params) => request<T>("DELETE", path, { params }),
};

export function errorMessage(err: unknown, fallback = "Something went wrong"): string {
  if (err instanceof ApiError) {
    return err.fieldErrors.length ? `${err.message}: ${err.fieldErrors.map((e) => `${e.field} ${e.message}`).join("; ")}` : err.message;
  }
  return err instanceof Error ? err.message : fallback;
}
