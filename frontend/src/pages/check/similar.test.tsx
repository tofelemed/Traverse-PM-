import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { AssetNode } from "../../api/types";
import { assetPage } from "../../test/answers";
import { ALERTS, ASSETS, TREE, fakeApi, sessionRoutes } from "../../test/fakeApi";
import { renderApp } from "../../test/renderApp";

const LONG = { timeout: 10_000 };

const PAST = {
  id: 9,
  number: "C-0009",
  asset_id: 6,
  asset_code: "K-101",
  closed_at: "2026-06-20T08:00:00Z",
  found: "Thrust bearing degradation",
  lessons: "Check the balance line first.",
};

const OTHER = {
  id: 8,
  number: "C-0008",
  asset_id: 6,
  asset_code: "K-101",
  asset_path: "",
  title: "Lube oil pressure",
  status: "Open",
  priority: "P2",
  assignee_id: null,
  assignee: null,
  due: null,
  overdue: false,
  outcome: null,
  alert_ids: [7],
  review_requested: false,
  created_at: "2026-10-20T08:00:00Z",
  updated_at: "2026-10-20T08:00:00Z",
  closed_at: null,
  lead_days: null,
  limit_at: null,
  act_by: null,
};

const K101 = (TREE as unknown as AssetNode[])[0]!.children[0]!.children[0]!;

describe("similar past cases on the equipment page", () => {
  function open(conditionActive: boolean, cases: object[] = []) {
    const routes = sessionRoutes(true);
    routes["GET /alerts"] = () => ({
      status: 200,
      body: {
        items: [{ ...ALERTS[0], condition_active: conditionActive }],
        next_cursor: null,
      },
    });
    routes["GET /assets/6"] = () => ({
      status: 200,
      body: assetPage(
        ASSETS.find((a) => a.id === 6)!,
        K101,
      ),
    });
    routes["GET /assets/6/loops"] = () => ({ status: 200, body: { loops: [], instruments: [] } });
    for (const quiet of ["/forecasts", "/models/1/status-periods"])
      routes[`GET ${quiet}`] = () => ({ status: 200, body: [] });
    routes["GET /cases/similar"] = () => ({ status: 200, body: [PAST] });
    routes["GET /cases"] = () => ({
      status: 200,
      body: { items: cases, next_cursor: null, total: cases.length },
    });
    const { calls } = fakeApi(routes);
    renderApp("/assets/6");
    return calls;
  }

  it("are shown while an alert is active", async () => {
    const calls = open(true);
    const list = await screen.findByRole("region", { name: "Similar past cases" }, LONG);
    expect(within(list).getByRole("link", { name: "C-0009" })).toHaveAttribute("href", "/cases/9");
    expect(within(list).getByText("Check the balance line first.")).toBeInTheDocument();
    const asked = calls.find((c) => c.path === "/cases/similar")!;
    expect(asked.query.get("asset_id")).toBe("6");
  }, 20_000);

  it("are neither asked for nor shown once the condition has returned to normal", async () => {
    const calls = open(false);
    await waitFor(() => expect(calls.some((c) => c.path === "/alerts")).toBe(true), LONG);
    await screen.findByRole("heading", { level: 1 }, LONG);
    await screen.findAllByText(/K-101/);
    expect(calls.some((c) => c.path === "/cases/similar")).toBe(false);
    expect(screen.queryByText("Similar past cases")).not.toBeInTheDocument();
  }, 20_000);

  it("are not what hides that an alert is in no open case", async () => {
    open(true, [OTHER]);
    const conclusion = await screen.findByRole("region", { name: "Conclusion" }, LONG);
    const other = await within(conclusion).findByRole("link", { name: "C-0008" }, LONG);
    expect(other.parentElement).toHaveTextContent("C-0008 is for another alert");
    expect(screen.queryByRole("link", { name: /^Open C-/ })).not.toBeInTheDocument();
  }, 20_000);
});
