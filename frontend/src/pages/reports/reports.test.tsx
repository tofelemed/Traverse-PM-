import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { TREE, asRole, fakeApi, sessionRoutes } from "../../test/fakeApi";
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
      forecast_at: at(-0.1),
      urgency: "High",
      limit_at: at(4),
      case_id: 9,
      case_number: "C-0009",
      other_case_id: null,
      other_case_number: null,
      lead_days: 6,
      act_by: at(-2).slice(0, 10),
      held_until: null,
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
            case_id: null,
            case_number: null,
            other_case_id: 9,
            other_case_number: "C-0009",
            urgency: null,
            limit_at: null,
            act_by: null,
          },
          {
            ...risk,
            asset_id: 7,
            asset_code: "P-3",
            case_id: null,
            case_number: null,
            forecast_at: null,
            urgency: null,
            limit_at: null,
            act_by: null,
          },
        ],
      }),
    });
    const user = userEvent.setup();
    renderApp("/performance");
    const list = await screen.findByRole("table", { name: "Equipment at risk" });
    expect(within(list).getByRole("columnheader", { name: "Raised" })).toBeVisible();
    expect(within(list).getByRole("row", { name: /P-1/ })).toHaveTextContent("NowC-0009");
    expect(within(list).getByRole("row", { name: /P-2/ })).toHaveTextContent(
      "Not within 30 days—No caseC-0009 is for another alert",
    );
    expect(within(list).getByRole("row", { name: /P-3/ })).toHaveTextContent("No forecast—No case");
    expect(
      screen.getByRole("button", { name: "1 of criticality not set, no limit in 30 days" }),
    ).toBeVisible();
    expect(screen.getByRole("button", { name: "1 of criticality A, no forecast" })).toBeVisible();
    expect(screen.getByRole("region", { name: "Value and risk" })).toHaveTextContent(
      "Open risks, 1 to act on now3",
    );
    const figure = screen.getByRole("button", { name: "1 of criticality A, within 7 days" });
    await user.click(figure);
    expect(figure).toHaveAttribute("aria-pressed", "true");
    expect(within(list).queryByText("P-2")).toBeNull();
    await user.click(figure);
    expect(within(list).getByText("P-2")).toBeVisible();
  });

  it("gives the equipment in a planned outage a column of its own", async () => {
    fakeApi({
      ...sessionRoutes(true),
      "GET /reports/open-risk": () => ({
        status: 200,
        body: [
          {
            asset_id: 5,
            asset_code: "P-1",
            asset_name: "Feed pump",
            criticality: "A",
            alert_id: 7,
            priority: "P1",
            raised_at: "2026-10-01T00:00:00Z",
            forecast_at: null,
            urgency: null,
            limit_at: null,
            case_id: null,
            case_number: null,
            other_case_id: null,
            other_case_number: null,
            lead_days: null,
            act_by: null,
            held_until: "2026-10-25T06:00:00Z",
          },
        ],
      }),
    });
    renderApp("/performance");
    expect(
      await screen.findByRole("button", { name: "1 of criticality A, planned outage" }),
    ).toBeVisible();
    const list = screen.getByRole("table", { name: "Equipment at risk" });
    expect(within(list).getByRole("row", { name: /P-1/ })).toHaveTextContent("Outage until 25 Oct");
  });
});

describe("alert quality (ISA-18.2)", () => {
  const source = (n: number) => ({
    asset_id: 100 + n,
    asset_code: `P-${n}`,
    asset_name: "Feed pump",
    model_id: 40 + n,
    model: "main",
    version: n === 2 ? null : 3,
    sensor: n % 2 ? `P${n}.TI1044.PV` : null,
    alert_id: 900 + n,
  });
  const last_at = "2026-10-20T08:30:00Z";
  const quality = {
    alerts: 48,
    frequent: Array.from({ length: 12 }, (_, i) => ({
      ...source(i + 1),
      count: 12 - i,
      share: (12 - i) / 48,
      last_at,
    })),
    returning: [{ ...source(1), returns: 5, last_at }],
    standing: [{ ...source(2), since: "2026-09-01T00:00:00Z", state: "Active-Acknowledged" }],
  };
  const open = (role: string) => {
    const { calls } = fakeApi({
      ...sessionRoutes(true),
      "GET /auth/me": () => ({ status: 200, body: { user: asRole(role), csrf_token: "c" } }),
      "GET /reports/alert-quality": () => ({ status: 200, body: quality }),
    });
    const { router } = renderApp("/performance");
    return { calls, router, user: userEvent.setup() };
  };

  it("lists one kind of troublesome source at a time, the first ten first", async () => {
    const { calls, user } = open("analyst");
    const panel = (await screen.findByText("Alert quality")).closest("section")!;
    const first = await within(panel).findByRole("row", { name: /P-1 / });
    expect(first).toHaveTextContent("TI-1044");
    expect(first).toHaveTextContent("1225 %");
    expect(within(first).getByRole("link")).toHaveAttribute("href", "/assets/101?alert=901");
    expect(within(panel).getAllByRole("row")).toHaveLength(11);
    await user.click(within(panel).getByRole("button", { name: "Show more" }));
    // the twelfth raised one alert only: nothing frequent about it
    expect(within(panel).getAllByRole("row")).toHaveLength(12);
    expect(within(panel).queryByRole("button", { name: /^Actions/ })).not.toBeInTheDocument();

    await user.click(within(panel).getByRole("button", { name: "Come and go" }));
    expect(within(panel).getAllByRole("row")).toHaveLength(2);
    await user.click(within(panel).getByRole("button", { name: "Standing" }));
    expect(within(panel).getByRole("row", { name: /P-2/ })).toHaveTextContent("Acknowledged");
    expect(calls.filter((c) => c.path === "/reports/alert-quality")).toHaveLength(1);
  });

  it("leads those who may change limits to the version in service", async () => {
    const { router, user } = open("model_engineer");
    const row = await screen.findByRole("row", { name: /P-1 / });
    await user.click(within(row).getByRole("button", { name: /^Actions/ }));
    await user.click(screen.getByRole("menuitem", { name: "Alert limits" }));
    expect(router.state.location.pathname).toBe("/models/41/versions/3");
  });
});
