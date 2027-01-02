import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import type { PlannedAction } from "../../api/cases";
import { NO_DETAILS } from "../../app/work";
import { CASE } from "../../test/answers";
import { fakeApi, sessionRoutes } from "../../test/fakeApi";
import { renderApp } from "../../test/renderApp";

const action = (id: number, description: string, over: Partial<PlannedAction>): PlannedAction => ({
  id,
  description,
  ...NO_DETAILS,
  owner_id: null,
  owner: null,
  due: null,
  status: "open",
  created_at: "2026-10-20T08:00:00Z",
  done_at: null,
  overdue: false,
  due_of_case: false,
  case_id: 6,
  case_number: "C-0006",
  case_title: "High bearing temperature",
  priority: "P2",
  work_order: null,
  assignee_id: null,
  asset_id: 6,
  asset_code: "K-101",
  asset_name: "Syngas compressor K-101",
  unit_id: 5,
  unit: "Ammonia unit",
  forecast_urgency: null,
  forecast_lower_h: null,
  forecast_upper_h: null,
  forecast_at: null,
  lead_days: null,
  limit_at: null,
  act_by: null,
  ...over,
});

const PLAN = [
  action(1, "Replace bearing", {
    by: "Maintenance",
    needs: "Stopped",
    hours: 6.5,
    parts: "Bearings",
  }),
  action(2, "Sample oil", { by: "Maintenance", needs: "Running", hours: 1 }),
  action(3, "Align coupling", { by: "Engineering", needs: "Stopped" }),
];

function open() {
  const routes = sessionRoutes(true);
  routes["GET /actions"] = () => ({ status: 200, body: PLAN });
  routes["GET /cases/6/people"] = () => ({ status: 200, body: [] });
  routes["PATCH /cases/6/actions/1"] = () => ({ status: 200, body: CASE });
  const { calls } = fakeApi(routes);
  renderApp("/actions");
  return { calls, user: userEvent.setup() };
}

describe("the action plan", () => {
  it("lists the work that needs the equipment stopped, with its hours", async () => {
    const { user } = open();
    await screen.findByText("Replace bearing");
    const figures = screen.getByRole("region", { name: "Action plan summary" });
    expect(figures).toHaveTextContent("Hours, 1 not estimated7.5");

    await user.selectOptions(screen.getByLabelText("Needs"), "Stopped");
    expect(screen.queryByText("Sample oil")).toBeNull();
    expect(figures).toHaveTextContent("Hours, 1 not estimated6.5");
    await user.selectOptions(screen.getByLabelText("Done by"), "Maintenance");
    expect(screen.queryByText("Align coupling")).toBeNull();
    expect(figures).toHaveTextContent("Hours6.5");
    expect(screen.getByRole("row", { name: /Replace bearing/ })).toHaveTextContent(
      "Parts: bearings",
    );
  });

  it("plans what the work takes", async () => {
    const { calls, user } = open();
    await user.click(await screen.findByRole("button", { name: "Plan: Replace bearing" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByLabelText("Parts")).toHaveValue("Bearings");
    await user.selectOptions(within(dialog).getByLabelText("Done by"), "Engineering");
    await user.clear(within(dialog).getByLabelText("Hours"));
    await user.clear(within(dialog).getByLabelText("Parts"));
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(calls.find((c) => c.method === "PATCH")?.body).toEqual({
        owner_id: null,
        due: null,
        by: "Engineering",
        needs: "Stopped",
        parts: null,
        hours: null,
      }),
    );
  });
});
