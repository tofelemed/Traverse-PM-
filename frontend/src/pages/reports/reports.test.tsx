import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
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
    const top = await screen.findByRole("region", { name: "Value and risk" });
    expect(top).toHaveTextContent("Estimated value, 1 of 2 findingsAED 42,000");
    expect(top).toHaveTextContent("Avoided events1");
    expect(top).toHaveTextContent("Failures announced, 2 missed1 of 4");
    expect(top).toHaveTextContent("Open risks0");
    const table = await screen.findByRole("table", { name: "Case-history indicators" });
    const row = (name: string) => within(table).getByRole("row", { name: new RegExp(name) });
    expect(row("False-alert rate")).toHaveTextContent("0.5 per model-week");
    expect(row("False-alert rate")).toHaveTextContent("3 false, 5 of 12 alerts judged");
    expect(row("Warnings")).toHaveTextContent("7On the watch list");
    expect(row("Early-warning lead time")).toHaveTextContent("6 h late");
    expect(row("Early-warning lead time")).toHaveTextContent(
      "Median of 2 true findings, 1 detected late; 2.2 d from the first deviation",
    );
    expect(row("Diagnostic accuracy")).toHaveTextContent("50 %");
    expect(row("Case cycle time")).toHaveTextContent("30 h");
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

  it("sorts the open risks by criticality and time, and filters by a figure", async () => {
    const day = 86_400_000;
    const at = (days: number) => new Date(Date.now() + days * day).toISOString();
    const risk = {
      asset_id: 5,
      asset_code: "P-1",
      asset_name: "Feed pump",
      criticality: "A",
      alert_id: 7,
      priority: "P1",
      raised_at: at(-3),
      urgency: "High",
      limit_at: at(4),
      case_id: 9,
      case_number: "C-0009",
      lead_days: 6,
      act_by: at(-2).slice(0, 10),
    };
    fakeApi({
      ...sessionRoutes(true),
      "GET /assets": () => ({ status: 200, body: TREE }),
      "GET /reports/open-risk": () => ({
        status: 200,
        body: [
          risk,
          {
            ...risk,
            asset_id: 6,
            asset_code: "P-2",
            criticality: null,
            urgency: null,
            limit_at: null,
            case_id: null,
            case_number: null,
            act_by: null,
          },
        ],
      }),
    });
    const user = userEvent.setup();
    renderApp("/performance");
    const list = await screen.findByRole("table", { name: "Equipment at risk" });
    expect(within(list).getByRole("row", { name: /P-1/ })).toHaveTextContent("NowC-0009");
    expect(within(list).getByRole("row", { name: /P-2/ })).toHaveTextContent("No case");
    expect(screen.getByRole("region", { name: "Value and risk" })).toHaveTextContent(
      "Open risks, 1 to act on now2",
    );
    const figure = screen.getByRole("button", { name: "1 of criticality A, within 7 days" });
    await user.click(figure);
    expect(figure).toHaveAttribute("aria-pressed", "true");
    expect(within(list).queryByText("P-2")).toBeNull();
    await user.click(figure);
    expect(within(list).getByText("P-2")).toBeVisible();
  });
});
