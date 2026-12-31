import { expect, test } from "@playwright/test";

import { mockCases } from "./caseMock";
import { mockApi } from "./mockApi";

test.use({ hasTouch: true });

test("Monitor and Work fit a tablet, upright and across, with a menu within reach", async ({
  page,
}) => {
  const { leaves, alerts } = await mockApi(page, { sites: 1, units: 2, perUnit: 6 });
  await mockCases(page, alerts);
  const pages = [
    "/fleet",
    "/units",
    "/equipment",
    `/assets/${leaves[0]!.id}`,
    "/alerts",
    "/sensors",
    "/cases",
    "/actions",
  ];
  for (const size of [
    { width: 768, height: 1024 },
    { width: 1024, height: 768 },
  ]) {
    await page.setViewportSize(size);
    for (const path of pages) {
      await page.goto(path);
      await page.waitForLoadState("networkidle");
      const heading = await page.getByRole("heading", { level: 1 }).boundingBox();
      expect(heading!.y, `${path}: the page starts near the top`).toBeLessThan(260);
      const over = await page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      );
      expect(over, `${path} at ${size.width} px`).toBeLessThanOrEqual(0);
    }
  }
  // Upright, the menu opens over the page and closes once a page is chosen.
  await page.setViewportSize({ width: 768, height: 1024 });
  await page.getByRole("button", { name: "Menu", exact: true }).tap();
  const menu = page.getByRole("dialog", { name: "Menu" });
  await menu.getByRole("link", { name: "Units" }).tap();
  await expect(page).toHaveURL(/\/units$/);
  await expect(menu).toBeHidden();
  // The buttons of a row stay on the screen in a table that scrolls sideways.
  await page.goto("/actions");
  await expect(page.getByRole("button", { name: /^Mark done/ })).toBeInViewport({ ratio: 1 });
});
