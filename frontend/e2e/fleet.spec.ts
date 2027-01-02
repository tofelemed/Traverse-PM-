import { expect, test } from "@playwright/test";

import { mockApi } from "./mockApi";

test.describe("SCR-01 overview, 500 assets", () => {
  test("loads in under 2 seconds (plan 6.2)", async ({ page }) => {
    await mockApi(page);
    const started = Date.now();
    await page.goto("/fleet");
    const summary = page.getByRole("region", { name: "Fleet summary" });
    await expect(summary.getByRole("link", { name: /^Monitored 500/ })).toBeVisible();
    await expect(
      page.getByRole("region", { name: "Equipment needing attention" }).getByRole("table"),
    ).toBeVisible();
    const elapsed = Date.now() - started;
    console.log(`overview with 500 assets ready in ${elapsed} ms`);
    expect(elapsed).toBeLessThan(2000);
  });

  test("journey: overview → unit → equipment", async ({ page }) => {
    await mockApi(page, { sites: 1, units: 2, perUnit: 5 });
    await page.goto("/fleet");
    await page
      .getByRole("navigation", { name: "Predictive Maintenance" })
      .getByRole("link", { name: "Units" })
      .click();
    await expect(page.getByRole("heading", { level: 1, name: "Units" })).toBeVisible();
    await page.getByRole("link", { name: "Unit 0.0" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Unit 0.0" })).toBeVisible();
    await page
      .getByRole("region", { name: "Equipment in the unit" })
      .getByRole("link", { name: /S0U0E3 Pump/ })
      .click();
    await expect(page).toHaveURL(/\/assets\/\d+/);
    await expect(page.getByRole("heading", { level: 1, name: "Pump S0U0E3" })).toBeVisible();
    await expect(page.getByText(/^Site 0, Unit 0\.0\. /)).toBeVisible();
    await page.getByRole("link", { name: "Back to Unit 0.0" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Unit 0.0" })).toBeVisible();
    await page.getByRole("link", { name: "Back to Units" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Units" })).toBeVisible();
  });

  test("an equipment's analysis is one click from the overview, or found by search (NFR-USE-01)", async ({
    page,
  }) => {
    await mockApi(page, { sites: 1, units: 2, perUnit: 5 });
    await page.goto("/fleet");
    await page
      .getByRole("region", { name: "Equipment needing attention" })
      .getByRole("link", { name: "S0U0E4" })
      .click();
    await expect(page.getByRole("heading", { level: 1, name: "Pump S0U0E4" })).toBeVisible();

    await page.goto("/fleet");
    await expect(page.getByRole("heading", { level: 1, name: "Overview" })).toBeVisible();
    await page.keyboard.press("/");
    await page.keyboard.type("S0U0E2");
    await expect(page.getByRole("option", { name: /S0U0E2/ })).toBeVisible();
    await page.keyboard.press("Enter");
    await expect(page.getByRole("heading", { level: 1, name: "Pump S0U0E2" })).toBeVisible();
  });

  test("the codes of the search stand on one line, and its hint is readable", async ({ page }) => {
    const { leaves } = await mockApi(page, { sites: 1, units: 2, perUnit: 5 });
    const items = ["TI1012", "VI1043A", "PDI10"].map((name, i) => ({
      id: i + 1,
      source_name: `S0U0E0.${name}.PV`,
      description: "Drive-end bearing temperature of the synthesis gas compressor",
      asset_id: leaves[0]!.id,
    }));
    await page.route("**/api/v1/tags?**", (route) =>
      route.fulfill({ json: { items, next_cursor: null } }),
    );
    for (const width of [1440, 1280]) {
      await page.setViewportSize({ width, height: 900 });
      await page.goto("/fleet");
      const field = page.getByRole("combobox", { name: /Search/ });
      const hint = await field.evaluate((input: HTMLInputElement) => {
        const { fontFamily, fontSize, letterSpacing } = getComputedStyle(input);
        const text = document.createElement("span");
        text.textContent = input.placeholder;
        Object.assign(text.style, { fontFamily, fontSize, letterSpacing, position: "fixed" });
        document.body.append(text);
        const clear = 16; // kept free for the cross that empties a search field
        const room = input.clientWidth - clear - text.offsetWidth;
        text.remove();
        return room;
      });
      expect(hint, `room left beside the hint at ${width}`).toBeGreaterThanOrEqual(0);
      await field.fill("bearing");
      const hits = page.getByRole("option");
      await expect(hits.nth(2)).toBeVisible();
      const codes = await hits
        .locator(".mono")
        .evaluateAll((all) => all.map((c) => c.clientHeight));
      expect(Math.max(...codes), `height of a code at ${width}`).toBeLessThan(25);
      const starts = await hits
        .locator(".sec")
        .evaluateAll((all) => all.map((text) => Math.round(text.getBoundingClientRect().left)));
      expect(new Set(starts).size, `places where the texts start at ${width}`).toBe(1);
    }
  });

  test("a summary figure opens the equipment list filtered by band", async ({ page }) => {
    await mockApi(page, { sites: 1, units: 2, perUnit: 6 });
    await page.goto("/fleet");
    await page.getByRole("link", { name: /^In watch \d+/ }).click();
    await expect(page).toHaveURL(/\/equipment\?band=Watch/);
    await expect(page.getByRole("heading", { level: 1, name: "Equipment" })).toBeVisible();
    const rows = page.getByRole("table").getByRole("row");
    await expect(rows.filter({ hasText: "Watch" }).first()).toBeVisible();
    await expect(rows.filter({ hasText: "Healthy" })).toHaveCount(0);
  });
});
