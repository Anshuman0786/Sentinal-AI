import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { expect, type Page } from "@playwright/test";

const here = dirname(fileURLToPath(import.meta.url));

export interface DemoCredentials {
  email: string;
  password: string;
  org_id: string;
  env_id: string;
  api_token: string;
}

/** Credentials written by scripts/demo_bootstrap.py, or null when the demo workspace was not set up. */
export function demoCredentials(): DemoCredentials | null {
  try {
    return JSON.parse(readFileSync(resolve(here, "../../.demo-credentials.json"), "utf8")) as DemoCredentials;
  } catch {
    return null;
  }
}

export async function signIn(page: Page, email: string, password: string): Promise<void> {
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page).toHaveURL(/\/app/);
}

/** Fails the test if the page reports a client-side crash or an uncaught exception. */
export function failOnPageErrors(page: Page): void {
  page.on("pageerror", (error) => {
    throw new Error(`Uncaught error in page: ${error.message}`);
  });
}

export const APP_PAGES = [
  "/app", "/app/services", "/app/map", "/app/live", "/app/metrics", "/app/logs", "/app/traces", "/app/incidents", "/app/incidents/history",
  "/app/anomalies", "/app/reports", "/app/feedback", "/app/integrations", "/app/keys", "/app/alert-rules", "/app/notifications",
  "/app/runbooks", "/app/models", "/app/team", "/app/usage", "/app/settings", "/app/system", "/app/account",
];
