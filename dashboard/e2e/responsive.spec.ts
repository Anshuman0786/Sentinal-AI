import { expect, test } from "@playwright/test";
import { demoCredentials, signIn } from "./helpers";

const demo = demoCredentials();
const PUBLIC = ["/", "/docs", "/pricing", "/login", "/register"];
const APP = ["/app", "/app/services", "/app/incidents", "/app/logs", "/app/integrations", "/app/usage"];

async function expectNoHorizontalOverflow(page: import("@playwright/test").Page, path: string) {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow, `${path} scrolls horizontally by ${overflow}px`).toBeLessThanOrEqual(1);
}

test("public pages fit a phone screen", async ({ page }) => {
  for (const path of PUBLIC) {
    await page.goto(path);
    await expect(page.locator("h1").first()).toBeVisible();
    await expectNoHorizontalOverflow(page, path);
  }
});

test("application pages fit a phone screen and the navigation drawer works", async ({ page }) => {
  test.skip(!demo, "demo workspace not bootstrapped");
  await signIn(page, demo!.email, demo!.password);
  for (const path of APP) {
    await page.goto(path);
    await expect(page.locator("h1").first()).toBeVisible();
    await expect(page.locator(".pixel-loader").first()).toBeHidden({ timeout: 20_000 });
    await expectNoHorizontalOverflow(page, path);
  }
  await page.getByRole("button", { name: "Open navigation menu" }).click();
  await page.getByRole("link", { name: "Dependency map" }).click();
  await expect(page).toHaveURL(/\/app\/map/);
});
