import { vi } from "vitest";

export interface MockCall {
  url: string;
  method: string;
  headers: Record<string, string>;
  body: unknown;
  credentials?: RequestCredentials;
}

/**
 * Replace `fetch` with a router: the first handler whose key is contained in
 * "<METHOD> <url>" answers. Returns the list of calls made.
 */
export function mockFetch(routes: Record<string, { status?: number; body?: unknown } | ((call: MockCall) => { status?: number; body?: unknown })>): MockCall[] {
  const calls: MockCall[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const call: MockCall = {
        url: String(input),
        method: init?.method ?? "GET",
        headers: (init?.headers ?? {}) as Record<string, string>,
        body: init?.body ? JSON.parse(String(init.body)) : undefined,
        credentials: init?.credentials,
      };
      calls.push(call);
      const key = Object.keys(routes).find((k) => `${call.method} ${call.url}`.includes(k));
      const route = key ? routes[key] : { status: 404, body: { detail: `no mock for ${call.method} ${call.url}` } };
      const { status = 200, body = {} } = typeof route === "function" ? route(call) : route;
      return new Response(status === 204 ? null : JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
    })
  );
  return calls;
}
