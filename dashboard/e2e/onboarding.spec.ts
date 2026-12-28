import { expect, test } from "@playwright/test";
import { failOnPageErrors } from "./helpers";

const INGEST_URL = process.env.E2E_INGEST_URL || "http://localhost:4318";

/**
 * New-customer journey against the real stack: register, create a project, create a key,
 * verify the ingestion path, send telemetry as an external client, and see it in the console.
 */
test("a new user can register, connect an application and see its telemetry", async ({ page, request }) => {
  failOnPageErrors(page);
  const id = Date.now().toString(36);
  const email = `e2e-${id}@e2e.example.com`;

  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Know what broke");
  await page.getByRole("link", { name: "Create an account" }).first().click();

  await page.getByLabel("Full name").fill("E2E Engineer");
  await page.getByLabel("Work email").fill(email);
  await page.getByLabel("Organization name").fill(`E2E Org ${id}`);
  await page.getByLabel(/^Password/).fill("a-long-e2e-passphrase");
  await page.getByRole("button", { name: "Create account" }).click();

  // Registration lands on Integrations with no project yet.
  await expect(page).toHaveURL(/\/app\/integrations/);
  await page.getByLabel("Project name").fill("Storefront API");
  await page.getByRole("button", { name: "Create project" }).click();
  await expect(page.getByText("Waiting for first event")).toBeVisible();

  // The key is shown once.
  await page.getByRole("button", { name: /Create key for/ }).click();
  const keyBlock = page.locator(".code-block", { hasText: "INGESTION KEY" });
  await expect(keyBlock).toBeVisible();
  const key = (await keyBlock.locator("pre").innerText()).trim();
  expect(key).toMatch(/^snt_[A-Za-z0-9_-]{30,}$/);
  await expect(page.getByText("cannot be shown again")).toBeVisible();
  await expect(page.locator(".code-block", { hasText: "CONFIGURE" }).first()).toContainText(key);

  // The built-in test sends real telemetry through the public endpoint and checks storage.
  await page.getByRole("button", { name: "Run connection test" }).click();
  await expect(page.getByText(/Ingestion path works/)).toBeVisible({ timeout: 40_000 });

  // An external client (this test) sends a trace and an error log with the customer key, over OTLP/JSON.
  const now = BigInt(Date.now()) * 1_000_000n;
  const resource = { attributes: [{ key: "service.name", value: { stringValue: "storefront" } }, { key: "service.version", value: { stringValue: "2.1.0" } }] };
  const traces = await request.post(`${INGEST_URL}/v1/traces`, {
    headers: { "x-sentinel-key": key },
    data: { resourceSpans: [{ resource, scopeSpans: [{ spans: [{ traceId: "5b8efff798038103d269b633813fc60c", spanId: "eee19b7ec3c1b174", name: "GET /products", kind: 2,
      startTimeUnixNano: String(now), endTimeUnixNano: String(now + 42_000_000n), attributes: [{ key: "http.response.status_code", value: { intValue: "200" } }] }] }] }] },
  });
  expect(traces.status()).toBe(200);
  const logs = await request.post(`${INGEST_URL}/v1/logs`, {
    headers: { "x-sentinel-key": key },
    data: { resourceLogs: [{ resource, scopeLogs: [{ logRecords: [{ timeUnixNano: String(now), severityNumber: 17, body: { stringValue: `e2e marker ${id}: card declined password=hunter2secret` }, traceId: "5b8efff798038103d269b633813fc60c" }] }] }] },
  });
  expect(logs.status()).toBe(200);
  expect((await request.post(`${INGEST_URL}/v1/traces`, { headers: { "x-sentinel-key": "snt_not-a-real-key-000000000000000000" }, data: {} })).status()).toBe(401);

  await expect(page.getByText("Receiving telemetry", { exact: true })).toBeVisible({ timeout: 30_000 });

  // The log is searchable, redacted, and linked to its trace.
  await page.goto(`/app/logs?q=${id}`);
  const row = page.getByText(new RegExp(`e2e marker ${id}`)).first();
  // Storage is asynchronous (gateway -> Kafka -> writer); search again until the record is queryable.
  await expect(async () => {
    await page.getByRole("button", { name: "Search", exact: true }).click();
    await expect(row).toBeVisible({ timeout: 3_000 });
  }).toPass({ timeout: 45_000 });
  await expect(page.getByText("hunter2secret")).toHaveCount(0);
  await expect(page.getByText(/password=\[REDACTED\]/).first()).toBeVisible();

  await page.goto("/app/traces/5b8efff798038103d269b633813fc60c");
  await expect(page.getByText("GET /products").first()).toBeVisible();

  await page.goto("/app/services");
  await expect(page.getByRole("link", { name: "storefront" })).toBeVisible({ timeout: 30_000 });

  // Key management shows the key by prefix only.
  await page.goto("/app/keys");
  await expect(page.getByText(key.slice(0, 12)).first()).toBeVisible();
  await expect(page.getByText(key)).toHaveCount(0);

  // Sign out ends the session server-side.
  await page.getByRole("button", { name: "Sign out" }).first().click();
  await expect(page).toHaveURL(/\/login/);
  await page.goto("/app");
  await expect(page).toHaveURL(/\/login/);
});

test("signing in with a wrong password shows an error and unauthenticated users are redirected", async ({ page }) => {
  await page.goto("/app/incidents");
  await expect(page).toHaveURL(/\/login/);
  await page.getByLabel("Email").fill("nobody@e2e.example.com");
  await page.getByLabel("Password", { exact: true }).fill("definitely-wrong-password");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("Invalid email or password");
});
