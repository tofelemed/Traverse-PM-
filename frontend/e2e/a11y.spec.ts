import { createRequire } from "node:module";

import { type Page, expect, test } from "@playwright/test";

import { mockCases } from "./caseMock";
import { mockContent } from "./contentMock";
import { mockApi } from "./mockApi";

/**
 * WCAG 2.1 AA check (plan 9.2): axe-core's WCAG 2.0 and 2.1 A and AA rules, colour contrast
 * included, run in the browser on every main screen with the light and the dark theme.
 * The unit tests check the sign-in page and the shell; this covers the screens' content.
 */
const axePath = createRequire(import.meta.url).resolve("axe-core/axe.min.js");

interface Violation {
  id: string;
  impact: string | null;
  help: string;
  nodes: { target: string[] }[];
}

async function violations(page: Page): Promise<string[]> {
  await page.addScriptTag({ path: axePath });
  const found = await page.evaluate(async () => {
    const axe = (window as unknown as { axe: { run: (...a: unknown[]) => Promise<unknown> } }).axe;
    const result = (await axe.run(document, {
      runOnly: { type: "tag", values: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"] },
    })) as { violations: Violation[] };
    return result.violations;
  });
  return found.map(
    (v) =>
      `${v.id} (${v.impact}): ${v.help} — ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`,
  );
}

test.describe("WCAG 2.1 AA (axe-core in the browser)", () => {
  for (const scheme of ["light", "dark"] as const) {
    test(`the main screens have no violations (${scheme} theme)`, async ({ page }) => {
      // Forty pages, each loaded and scanned in turn.
      test.setTimeout(180_000);
      await page.emulateMedia({ colorScheme: scheme });
      const { leaves, alerts } = await mockApi(page, { sites: 1, units: 2, perUnit: 6 });
      // The administrator stays signed in: every page is scanned with its content.
      await mockCases(page, alerts, { keepUser: true });
      await mockContent(page, leaves[0]!);
      const asset = leaves[0]!.id;
      await page.goto("/units");
      const unit = (await page.getByRole("link", { name: "Unit 0.0" }).getAttribute("href"))!;
      await page.evaluate(
        (id) =>
          fetch("/api/v1/cases", { method: "POST", body: JSON.stringify({ alert_ids: [id] }) }),
        alerts[0]!.id,
      );
      // Each with words that only its content has: an empty or refused page would pass.
      const screens: [string, string | RegExp][] = [
        ["/fleet", "Equipment needing attention"],
        ["/units", "Unit 0.0"],
        ["/equipment", "S0U0E0"],
        [unit, "S0U0E0"],
        [`/assets/${asset}`, "Deviation Index"],
        [`/assets/${asset}?tab=diagnosis`, "Seal leak"],
        [`/assets/${asset}?tab=forecast`, "alert limit 25.0 %"],
        [`/assets/${asset}?tab=sensors`, "Not in the model"],
        [`/assets/${asset}?tab=startup`, "Usual range"],
        [`/assets/${asset}?tab=loop`, "Verdict"],
        [`/assets/${asset}?tab=compare`, "Drive-end bearing temperature"],
        ["/alerts", "2 alerts"],
        ["/alerts?alert=1", "History"],
        ["/cases", "C-0001"],
        ["/cases/1", "Activity"],
        ["/actions", "Inspect the mechanical seal"],
        ["/sensors", "Frozen value"],
        ["/sensors?tab=rules", "Stale after"],
        ["/setup", "Tag mapping"],
        ["/setup/plant", "S0U0E0"],
        ["/setup/plant?view=list", "S0U0E0"],
        ["/setup/tags", "P101.TI1.PV"],
        ["/setup/tags/calculated", "Pump efficiency"],
        ["/setup/types", "Centrifugal pump"],
        ["/setup/types?tab=roles", "de_bearing_temp"],
        ["/setup/history", "Coverage by equipment"],
        ["/setup/history?tab=connections", "plant-pi"],
        ["/models", "S0U0E0 / main"],
        ["/reviews", "Review requests"],
        ["/models/1/build/1", "Training period"],
        ["/models/1/versions/1", "S0U0E0 / main"],
        ["/models/1/versions/1?tab=comparison", "known faults"],
        ["/library", "Seal leak"],
        ["/system/ingestion", "P101.XX.PV"],
        ["/system/notifications", "Quiet hours"],
        ["/performance", "False-alert rate"],
        ["/admin", "Vic Viewer"],
        ["/admin?tab=keys", "Site A gateway"],
        ["/admin?tab=notification-log", "P1 alert"],
        ["/admin?tab=priority", "A, critical"],
        ["/admin?tab=retention", "Raw samples"],
        ["/admin?tab=plant", "Plant time zone"],
        ["/admin?tab=audit", "alarm hi"],
      ];
      const report: string[] = [];
      for (const [path, content] of screens) {
        await page.goto(path);
        await expect.soft(page.getByRole("main"), path).toContainText(content);
        await page.waitForLoadState("networkidle");
        for (const line of await violations(page)) report.push(`${path}: ${line}`);
      }
      expect(report, report.join("\n")).toEqual([]);
    });
  }
});
