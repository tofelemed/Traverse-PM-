import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { TREE, fakeApi, sessionRoutes } from "../../test/fakeApi";
import { renderApp } from "../../test/renderApp";

const INDICATORS = {
  start: "2026-08-01T00:00:00Z",
  end: "2026-10-30T00:00:00Z",
  scope: null,
  alerts: 12,
  warnings: 7,
  judged: 5,
  false_alerts: 3,
  false_share: 0.25,
  model_weeks: 6,
  false_per_model_week: 0.5,
  false_target: 1,
  cases_closed: 5,
  true_findings: 2,
  median_lead_h: -6,
  median_first_lead_h: 52,
  lead_cases: 2,
  detected_late: 1,
  accuracy: 0.5,
  ranked: 2,
  median_cycle_h: 30,
  avoided: 1,
  failures_announced: 1,
  failures_late: 1,
  failures_missed: 2,
  value: 42000,
  valued: 1,
  currency: "AED",
};

describe("reports (PHI-001 §13.2)", () => {
  it("shows the case-history indicators with their aims", async () => {
    const { calls } = fakeApi({
      ...sessionRoutes(true),
      "GET /assets": () => ({ status: 200, body: TREE }),
      "GET /reports/indicators": () => ({ status: 200, body: INDICATORS }),
      "GET /reports/breakdown": (c) => ({
        status: 200,
        body: [
          {
            key: c.query.get("by") === "month" ? "2026-10" : "U-1",
            label: "Ammonia unit",
            indicators: { ...INDICATORS, false_per_model_week: 1.5 },
          },
        ],
      }),
      "GET /reports/repeated-findings": () => ({
        status: 200,
        body: [
          {
            asset_id: 5,
            asset_code: "P-1",
            asset_name: "Feed pump",
            mode_id: 1,
            mode: "Seal leak",
            count: 2,
            failures: 1,
            first_closed: "2026-08-02T00:00:00Z",
            last_closed: "2026-10-02T00:00:00Z",
            case_ids: [3, 9],
          },
        ],
      }),
    });
    renderApp("/reports");
    const table = await screen.findByRole("table", { name: "Case-history indicators" });
    const row = (name: string) => within(table).getByRole("row", { name: new RegExp(name) });
    expect(row("False-alert rate")).toHaveTextContent("0.5 per model-week");
    expect(row("False-alert rate")).toHaveTextContent("3 false, 5 of 12 alerts judged");
    expect(row("Warnings")).toHaveTextContent("7On the watch list");
    expect(row("Early-warning lead time")).toHaveTextContent("6 h late");
    expect(row("Early-warning lead time")).toHaveTextContent(
      "Median of 2 true findings, 1 detected late; 2.2 d from the first deviation",
    );
    expect(row("Failures announced")).toHaveTextContent("1 of 4");
    expect(row("Failures announced")).toHaveTextContent("1 alerted late, 2 missed");
    expect(row("Estimated value")).toHaveTextContent("AED 42,000");
    expect(row("Diagnostic accuracy")).toHaveTextContent("50 %");
    expect(row("Case cycle time")).toHaveTextContent("30 h");
    expect(row("Avoided events")).toHaveTextContent("Of 2 true findings");
    expect(calls.find((c) => c.path === "/reports/indicators")!.query.get("start")).toBeTruthy();
    const units = await screen.findByRole("table", { name: "Indicators by unit" });
    expect(within(units).getByRole("row", { name: /Ammonia unit/ })).toHaveTextContent(
      "1.5 above aim",
    );
    expect(
      await screen.findByRole("img", { name: /False alerts by month\. Oct 2026: 1.5/ }),
    ).toBeVisible();
    const repeats = await screen.findByRole("table", { name: "Repeated findings" });
    expect(within(repeats).getByRole("link", { name: "C-0009" })).toHaveAttribute(
      "href",
      "/cases/9",
    );
  });
});
