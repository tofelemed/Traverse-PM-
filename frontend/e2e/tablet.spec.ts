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
    "/performance",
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
      const cut = await page.evaluate(() => [
        ...[...document.querySelectorAll(".tw")]
          .filter((table) => table.scrollWidth > table.clientWidth)
          .map((table) => `table ${table.textContent.slice(0, 40)}`),
        ...[...document.querySelectorAll(".kpi")]
          .filter((card) => card.scrollWidth > card.clientWidth)
          .map((card) => `figure ${card.textContent}`),
      ]);
      expect(cut, `${path} at ${size.width} px: values cut at the edge`).toEqual([]);
    }
  }
  // Upright, the menu opens over the page and closes once a page is chosen.
  await page.setViewportSize({ width: 768, height: 1024 });
  await page.getByRole("button", { name: "Menu", exact: true }).tap();
  const menu = page.getByRole("dialog", { name: "Menu" });
  await menu.getByRole("link", { name: "Units" }).tap();
  await expect(page).toHaveURL(/\/units$/);
  await expect(menu).toBeHidden();
  // The buttons of a row are on the screen without scrolling sideways.
  await page.goto("/actions");
  await expect(page.getByRole("button", { name: /^Mark done/ })).toBeInViewport({ ratio: 1 });
});
