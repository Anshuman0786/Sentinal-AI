import { expect, test } from "@playwright/test";
import { APP_PAGES, demoCredentials, failOnPageErrors, signIn } from "./helpers";

const demo = demoCredentials();

/**
 * Investigation workflow on the demo workspace. Requires:
 *   python3 scripts/demo_bootstrap.py && docker compose --profile demo up -d
 *   python3 telemetry/fault_injection/run_scenario.py run db_pool_exhaustion --duration 150   (after ~6 minutes of baseline)
 */
test.describe("incident investigation", () => {
  test.skip(!demo, "demo workspace not bootstrapped (scripts/demo_bootstrap.py)");

  test("every application page renders real data without errors", async ({ page }) => {
    failOnPageErrors(page);
    await signIn(page, demo!.email, demo!.password);
    for (const path of APP_PAGES) {
      await page.goto(path);
      await expect(page.locator("h1").first()).toBeVisible();
      await expect(page.locator(".alert-error"), `${path} shows an error`).toHaveCount(0);
      await expect(page.locator(".pixel-loader").first()).toBeHidden({ timeout: 20_000 });
    }
    await page.goto("/app/map");
    for (const service of ["checkout", "payment", "inventory", "db-service"]) {
      await expect(page.locator(".service-map").getByText(service, { exact: true }).first()).toBeVisible();
    }
  });

  test("an injected fault appears as an incident that can be investigated, acknowledged, resolved and rated", async ({ page }) => {
    failOnPageErrors(page);
    await signIn(page, demo!.email, demo!.password);
    await page.goto("/app/incidents?status=all&sort=recent");
    const first = page.locator(".incident-card").first();
    test.skip((await first.count()) === 0 && (await page.getByText(/No (active )?incidents/).count()) > 0, "no incident yet - inject a fault first");
    await expect(first).toBeVisible();
    await first.click();
    await expect(page).toHaveURL(/\/app\/incidents\/[0-9a-f-]{36}/);

    // Ranked candidates with visible factors, evidence, and a report that says it is not LLM-generated.
    await expect(page.getByRole("heading", { name: /Root-cause candidates/ })).toBeVisible();
    await expect(page.locator(".rca-card").first()).toContainText("Rank #1");
    await expect(page.locator(".rca-card").first()).toContainText("Ranking score");
    await expect(page.getByRole("heading", { name: /Investigation report/ })).toBeVisible();
    await expect(page.getByText(/Deterministic report · not LLM-generated|LLM-generated ·/)).toBeVisible();
    expect(await page.locator(".evidence-box").count()).toBeGreaterThan(2);

    // Every citation in the report points at an evidence item on the page.
    const cites = await page.locator("#report a.cite").evaluateAll((els) => Array.from(new Set(els.map((e) => e.getAttribute("href") ?? ""))));
    expect(cites.length).toBeGreaterThan(0);
    for (const href of cites) await expect(page.locator(href)).toHaveCount(1);
    await page.locator("#report a.cite").first().click();
    await expect(page.locator(".evidence-box.is-highlighted")).toHaveCount(1);

    // Lifecycle: reopen if a previous run resolved it, then acknowledge -> resolve.
    if (await page.getByRole("button", { name: "Reopen" }).count()) await page.getByRole("button", { name: "Reopen" }).click();
    const ack = page.getByRole("button", { name: "Acknowledge" });
    if (await ack.count()) {
      await ack.click();
      await expect(page.locator("#overview .status-acknowledged")).toBeVisible();
    }
    await page.getByLabel("Note for the status change").fill("verified by end-to-end test");
    await page.getByRole("button", { name: "Resolve" }).click();
    await expect(page.locator("#overview .status-resolved")).toBeVisible();
    await expect(page.locator("#timeline")).toContainText("verified by end-to-end test");

    // Feedback is recorded and shown.
    await page.getByLabel("Notes (optional)").fill("confirmed by e2e run");
    await page.getByRole("button", { name: "Correct", exact: true }).click();
    await expect(page.getByText('Feedback recorded: correct')).toBeVisible();
    await expect(page.locator(".feedback-history")).toContainText("confirmed by e2e run");

    await page.goto("/app/incidents/history");
    await expect(page.locator(".incident-card").first()).toBeVisible();
    await page.goto("/app/feedback");
    await expect(page.getByText("confirmed by e2e run").first()).toBeVisible();
  });
});
