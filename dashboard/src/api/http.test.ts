import { describe, expect, it, vi } from "vitest";
import { mockFetch } from "../test/helpers";
import { api, ApiError, buildUrl, errorMessage, setUnauthorizedHandler } from "./http";

describe("http client", () => {
  it("builds URLs and drops empty parameters", () => {
    expect(buildUrl("/x", { a: 1, b: "", c: null, d: undefined, e: false })).toBe("/api/v1/x?a=1&e=false");
  });

  it("sends the session cookie and never a stored token", async () => {
    const calls = mockFetch({ "GET /api/v1/auth/me": { body: { ok: true } } });
    await api.get("/auth/me");
    expect(calls[0].credentials).toBe("include");
    expect(calls[0].headers.Authorization).toBeUndefined();
    expect(window.localStorage?.getItem?.("sentinel_token") ?? null).toBeNull();
  });

  it("echoes the CSRF cookie on unsafe requests only", async () => {
    document.cookie = "sentinel_csrf=csrf-abc";
    const calls = mockFetch({ "/api/v1/things": { body: {} } });
    await api.get("/things");
    await api.post("/things", { a: 1 });
    await api.delete("/things");
    expect(calls[0].headers["X-CSRF-Token"]).toBeUndefined();
    expect(calls[1].headers["X-CSRF-Token"]).toBe("csrf-abc");
    expect(calls[2].headers["X-CSRF-Token"]).toBe("csrf-abc");
  });

  it("turns API errors into ApiError with the server message and field errors", async () => {
    mockFetch({ "POST /api/v1/x": { status: 422, body: { detail: "Invalid request", errors: [{ field: "email", message: "is required" }] } } });
    const err = (await api.post("/x", {}).catch((e) => e)) as ApiError;
    expect(err).toBeInstanceOf(ApiError);
    expect(err.status).toBe(422);
    expect(errorMessage(err)).toBe("Invalid request: email is required");
  });

  it("notifies the auth layer when a session expires, but not for auth endpoints", async () => {
    const handler = vi.fn();
    setUnauthorizedHandler(handler);
    mockFetch({ "/api/v1/orgs": { status: 401, body: { detail: "Session is invalid or expired" } }, "/api/v1/auth/login": { status: 401, body: { detail: "Invalid email or password" } } });
    await api.get("/orgs").catch(() => undefined);
    await api.post("/auth/login", {}).catch(() => undefined);
    expect(handler).toHaveBeenCalledTimes(1);
    setUnauthorizedHandler(null);
  });

  it("reports an unreachable API with a readable message", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    const err = (await api.get("/x").catch((e) => e)) as ApiError;
    expect(err).toBeInstanceOf(ApiError);
    expect(err.message).toMatch(/Cannot reach the SentinelAI API/);
  });
});
