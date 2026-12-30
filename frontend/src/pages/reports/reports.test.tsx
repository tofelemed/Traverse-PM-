import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { TREE, fakeApi, sessionRoutes } from "../../test/fakeApi";
import { renderApp } from "../../test/renderApp";

const INDICATORS = {
  start: "2026-08-01T00:00:00Z",
  end: "2026-10-30T00:00:00Z",
  scope: null,
  alerts: 12,
  false_alerts: 3,
  false_share: 0.25,
  model_weeks: 6,
  false_per_model_week: 0.5,
  false_target: 1,
  cases_closed: 5,
  true_findings: 2,
  median_lead_h: 52,
  lead_cases: 2,
  accuracy: 0.5,
  ranked: 2,
  median_cycle_h: 30,
  avoided: 2,
};

describe("reports (PHI-001 §13.2)", () => {
  it("shows the five case-history indicators with their aims", async () => {
    const { calls } = fakeApi({
      ...sessionRoutes(true),
      "GET /assets": () => ({ status: 200, body: TREE }),
      "GET /reports/indicators": () => ({ status: 200, body: INDICATORS }),
    });
    renderApp("/reports");
    const table = await screen.findByRole("table", { name: "Case-history indicators" });
    const row = (name: string) => within(table).getByRole("row", { name: new RegExp(name) });
    expect(row("False-alert rate")).toHaveTextContent("0.5 per model-week");
    expect(row("False-alert rate")).toHaveTextContent("3 of 12 alerts (25 %)");
    expect(row("Early-warning lead time")).toHaveTextContent("2.2 d");
    expect(row("Diagnostic accuracy")).toHaveTextContent("50 %");
    expect(row("Case cycle time")).toHaveTextContent("30 h");
    expect(row("Avoided events")).toHaveTextContent("of 2");
    expect(calls.find((c) => c.path === "/reports/indicators")!.query.get("start")).toBeTruthy();
  });
});
