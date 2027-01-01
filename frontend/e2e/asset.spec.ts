import { expect, test } from "@playwright/test";

import { json } from "./answer";
import { mockApi } from "./mockApi";

test.describe("SCR-03 equipment analysis", () => {
  test("journey: trends, diagnosis, time to limit and sensors of one equipment (NFR-USE-01)", async ({
    page,
  }) => {
    await mockApi(page, { sites: 1, units: 1, perUnit: 3 });
    await page.goto("/fleet");
    await page
      .getByRole("region", { name: "Deviation of Pump S0U0E0" })
      .getByRole("link", { name: "Review" })
      .click(); // 1
    await expect(page.getByRole("heading", { level: 1, name: "Pump S0U0E0" })).toBeVisible();
    await expect(page.getByRole("img", { name: /^Deviation Index, last/ })).toBeVisible();
    await expect(page.getByRole("img", { name: /TI1\.PV actual and predicted/ })).toBeVisible();

    // One way back, and the period beside the tabs it governs.
    await expect(page.getByRole("link", { name: "Back to Overview" })).toHaveCount(1);
    await expect(page.getByRole("navigation", { name: /breadcrumb/i })).toHaveCount(0);
    const period = page.getByRole("button", { name: /^Last 7 days/ });
    await expect(period).toBeVisible();

    // A contributor toggles its trend.
    await page.getByRole("button", { name: /^FI-3 sensor 3/ }).click();
    await expect(page.getByRole("img", { name: /FI3\.PV actual and predicted/ })).toBeVisible();

    const tabs = page.getByRole("tablist", { name: "Analysis" });
    await tabs.getByRole("tab", { name: "Diagnosis" }).click();
    await expect(page.getByRole("button", { name: /Seal leak .* 82 %/ })).toBeVisible();
    await expect(page.getByRole("checkbox", { name: "Inspect the mechanical seal" })).toBeVisible();
    await expect(period).toHaveCount(0);

    await tabs.getByRole("tab", { name: "Time to limit" }).click();
    await expect(page.getByText(/Reaches 25 in .* \(median 5\.0 d\)/)).toBeVisible();

    await tabs.getByRole("tab", { name: "Start-up" }).click();
    await expect(page.getByRole("img", { name: /since the start of 20 Oct/ })).toBeVisible();

    await tabs.getByRole("tab", { name: /Sensors/ }).click();
    const sensors = page.getByRole("row", { name: /^TI-1 sensor 1 / });
    await expect(sensors).toContainText("Good");
    await expect(page.getByRole("row", { name: /^VI-4 casing vibration/ })).toContainText("C");
    await sensors.getByRole("link", { name: "Chart" }).click();
    await expect(tabs.getByRole("tab", { name: "Trends" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
  });

  test("journey: the control loop and its instruments, and linking another loop", async ({
    page,
  }) => {
    const { leaves } = await mockApi(page, { sites: 1, units: 1, perUnit: 3 });
    let sent: unknown = null;
    await page.route("**/api/v1/assets/*/loops", (route) => {
      if (route.request().method() !== "PUT") return route.fallback();
      sent = route.request().postDataJSON();
      return json(route, { loops: [], instruments: [] });
    });
    await page.goto(`/assets/${leaves[0]!.id}`);
    // One finding on the loop and one instrument that needs maintenance.
    await page.getByRole("tab", { name: "Control loop (2)" }).click();
    await expect(
      page.getByText("Suspected: a valve that does not follow its signal"),
    ).toBeVisible();
    await expect(page.getByText("Signs of sticking, evidence 0.78 of 1")).toBeVisible();
    await expect(page.getByRole("img", { name: /Evidence of a fault in loop/ })).toBeVisible();
    const reported = page.getByRole("table", { name: "Conditions reported in this period" });
    await expect(reported.getByRole("row", { name: /FV1001/ })).toContainText("Still active");
    await expect(reported.getByRole("row", { name: /FT1001/ })).toContainText("Broken signal wire");

    await page.getByRole("button", { name: "Link loops" }).click();
    const dialog = page.getByRole("dialog", { name: /Control loops and instruments/ });
    await dialog.getByLabel("Find").fill("1002");
    await expect(dialog.getByRole("checkbox", { name: /FIC1001/ })).toBeChecked();
    await dialog.getByRole("checkbox", { name: /PIC1002/ }).check();
    await dialog.getByRole("button", { name: "Save" }).click();
    await expect(dialog).toBeHidden();
    const site = "SITE-A";
    expect(sent).toEqual({
      loops: [
        { site, loop_id: "FIC1001" },
        { site, loop_id: "PIC1002" },
      ],
      instruments: [
        { site, device_id: "d-1" },
        { site, device_id: "d-2" },
      ],
    });
  });

  test("journey: from an alert to its equipment", async ({ page }) => {
    const { alerts } = await mockApi(page, { sites: 1, units: 2, perUnit: 6 });
    const alert = alerts[0]!;
    await page.goto(`/assets/${alert.asset_id}?alert=${alert.id}`);
    await expect(
      page.getByRole("heading", { level: 1, name: `Pump ${alert.asset_code}` }),
    ).toBeVisible();
    const conclusion = page.getByRole("region", { name: "Conclusion" });
    await expect(conclusion.getByText(/P1, unacknowledged, raised/)).toBeVisible();
    // The cause and what to check stand above the evidence.
    await expect(conclusion).toContainText("Seal leak");
    await expect(conclusion).toContainText("Inspect the mechanical seal");
    await expect(page.getByRole("button", { name: /^Acknowledge \(\d+\)/ })).toBeVisible();
  });
});

test.describe("NFR-PERF-03 trend rendering", () => {
  test("an equipment with 800-point trends renders in under 3 seconds", async ({ page }) => {
    const { leaves } = await mockApi(page, { sites: 1, units: 1, perUnit: 3 }, 800);
    const started = Date.now();
    await page.goto(`/assets/${leaves[0]!.id}`);
    await expect(page.getByRole("img", { name: /^Deviation Index, last/ })).toBeVisible();
    await expect(page.getByRole("img", { name: /actual and predicted/ })).toHaveCount(2);
    const elapsed = Date.now() - started;
    console.log(`equipment analysis with 800-point trends rendered in ${elapsed} ms`);
    expect(elapsed).toBeLessThan(3000);
  });
});
