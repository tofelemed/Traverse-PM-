import { expect, test } from "@playwright/test";

import { mockApi } from "./mockApi";

test.describe("SCR-02 alert list", () => {
  test("journey: acknowledge one alert, shelve both, then open an equipment from its alert", async ({
    page,
  }) => {
    await mockApi(page, { sites: 1, units: 2, perUnit: 6 });
    await page.goto("/alerts");
    const queue = page.getByRole("region", { name: "Alert queue" });
    const rows = queue.getByRole("row", { name: /^Select alert A-/ });
    await expect(rows).toHaveCount(2); // the two Alert assets in this fleet

    await queue.getByRole("checkbox", { name: "Select alert A-1" }).check();
    await page.getByRole("button", { name: "Acknowledge", exact: true }).click();
    const ack = page.getByRole("dialog", { name: "Acknowledge 1 alert" });
    await ack.getByLabel(/Comment/).fill("Checked on the DCS");
    await ack.getByRole("button", { name: "Acknowledge" }).click();
    await expect(ack).toBeHidden();
    await expect(queue.getByRole("row", { name: /^Select alert A-1 / })).toContainText(
      "Acknowledged",
    );

    await queue.getByRole("checkbox", { name: "Select alert A-1" }).check();
    await queue.getByRole("checkbox", { name: "Select alert A-2" }).check();
    await page.getByRole("button", { name: "Shelve", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "Shelve 2 alerts" });
    await dialog.getByRole("button", { name: "Shelve" }).click();
    await expect(dialog.getByText("Enter a reason to shelve.")).toBeVisible();
    await dialog.getByLabel("For", { exact: true }).selectOption("240");
    await dialog.getByLabel(/Reason/).fill("pump swap on unit 0");
    await dialog.getByRole("button", { name: "Shelve" }).click();
    await expect(dialog).toBeHidden();

    await page.getByRole("button", { name: /^Shelved \d/ }).click();
    await expect(queue.getByRole("row", { name: /^Select alert A-/ })).toHaveCount(2);
    await expect(queue.getByRole("row", { name: /^Select alert A-1 / })).toContainText("Shelved");

    await queue
      .getByRole("row", { name: /^Select alert A-1 / })
      .getByRole("link")
      .click();
    await expect(page).toHaveURL(/\/assets\/\d+\?alert=1/);
    await expect(page.getByRole("heading", { level: 1 })).toContainText("Pump");
  });

  test("filters live in the URL, so a link reopens the same list", async ({ page }) => {
    await mockApi(page, { sites: 1, units: 1, perUnit: 6 });
    await page.goto("/alerts?priority=P1&state=Active-Unacknowledged");
    await expect(page.getByRole("combobox", { name: "Priority" })).toHaveValue("P1");
    await expect(page.getByRole("combobox", { name: "State" })).not.toHaveValue("");
    await page.getByRole("tab", { name: "Watch list" }).click();
    await expect(page).toHaveURL(/severity=Warning/);
    await page.reload();
    await expect(page.getByRole("tab", { name: "Watch list" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    await expect(page.getByRole("combobox", { name: "Priority" })).toHaveValue("P1");
  });

  test("with the details open the filters stay on one line and the rows keep their height", async ({
    page,
  }) => {
    await mockApi(page, { sites: 1, units: 2, perUnit: 6 });
    for (const width of [1440, 1280]) {
      await page.setViewportSize({ width, height: 900 });
      await page.goto("/alerts?alert=1");
      await expect(page.getByRole("complementary", { name: "Alert A-1" })).toBeVisible();
      const lines = await page
        .getByRole("group", { name: "Filters" })
        .locator("select, input, button")
        .evaluateAll((fields) =>
          fields
            .map((field) => field.getBoundingClientRect())
            .filter((box) => box.width > 1)
            .map((box) => Math.round((box.top + box.bottom) / 2)),
        );
      expect(Math.max(...lines) - Math.min(...lines), `filters at ${width}`).toBeLessThan(4);
      const row = page.getByRole("row", { name: /^Select alert A-1 / });
      expect((await row.boundingBox())!.height, `a row with its menu at ${width}`).toBeLessThan(40);
    }
  });
});
