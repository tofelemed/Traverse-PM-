import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import type { CaseDetail } from "../../api/cases";
import { fakeApi, sessionRoutes } from "../../test/fakeApi";
import { renderApp } from "../../test/renderApp";

const CASE = {
  id: 6,
  number: "C-0006",
  title: "High bearing temperature",
  asset_id: 6,
  asset_code: "K-101",
  asset_name: "Syngas compressor K-101",
  status: "Monitoring",
  priority: "P2",
  priority_set: false,
  assignee_id: null,
  assignee: null,
  due: null,
  work_order: null,
  overdue: false,
  outcome: null,
  review_requested: false,
  alert_ids: [],
  created_at: "2026-10-20T08:00:00Z",
  updated_at: "2026-10-20T08:00:00Z",
  closed_at: null,
  confirmed_mode_id: null,
  value_estimate: null,
  lessons: null,
  dcs_alarm_at: null,
  functional_failure_at: null,
  cancel_reason: null,
  created_by: 1,
  snapshot: { taken_at: "2026-10-20T08:00:00Z", alerts: [], models: [] },
  activities: [],
  actions: [],
  attachments: [],
} as unknown as CaseDetail;

const REFUSED = { status: 503, body: { status: 503, title: "The server is restarting" } };

function casePage() {
  const routes = sessionRoutes(true);
  const stored = { now: CASE };
  /** What the server does with a change. */
  const change = (next: object) => {
    stored.now = { ...stored.now, ...next };
    return { status: 200, body: stored.now };
  };
  routes["GET /cases/6"] = () => ({ status: 200, body: stored.now });
  routes["GET /cases/6/people"] = () => ({ status: 200, body: [] });
  routes["GET /assets/6"] = () => ({ status: 200, body: { id: 6, asset_type: null } });
  const api = fakeApi(routes);
  return { ...api, routes, change, user: userEvent.setup(), ...renderApp("/cases/6") };
}

describe("one case", () => {
  it("keeps an entry that could not be saved, and clears it once it is", async () => {
    const { routes, user, calls } = casePage();
    routes["POST /cases/6/activities"] = () => REFUSED;
    const entry = await screen.findByLabelText("New entry");
    await user.type(entry, "Oil is dark");
    await user.click(screen.getByRole("button", { name: "Add" }));
    const log = screen.getByRole("region", { name: "Activity" });
    expect(await within(log).findByText("The server is restarting")).toBeVisible();
    expect(entry).toHaveValue("Oil is dark");

    routes["POST /cases/6/activities"] = () => ({
      status: 201,
      body: { ...CASE, updated_at: "2026-10-21T08:00:00Z" },
    });
    await user.click(screen.getByRole("button", { name: "Add" }));
    await waitFor(() => expect(entry).toHaveValue(""));
    expect(calls.filter((c) => c.method === "POST").map((c) => c.body)).toEqual([
      { type: "comment", body: "Oil is dark" },
      { type: "comment", body: "Oil is dark" },
    ]);
  });

  it("keeps an unsaved work order when a comment is added, and asks before leaving", async () => {
    const { routes, change, user, router } = casePage();
    // Another person raised the priority in the meantime.
    routes["POST /cases/6/activities"] = () =>
      change({ updated_at: "2026-10-21T08:00:00Z", priority: "P1" });
    await user.type(await screen.findByLabelText("Work order"), "WO-77");
    await user.type(screen.getByLabelText("New entry"), "Seen on site{Enter}");
    await waitFor(() => expect(screen.getByLabelText("Priority")).toHaveValue("P1"));
    expect(screen.getByLabelText("Work order")).toHaveValue("WO-77");

    await user.click(screen.getByRole("link", { name: "Back to Cases" }));
    const ask = await screen.findByRole("dialog", { name: "Leave without saving?" });
    await user.click(within(ask).getByRole("button", { name: "Cancel" }));
    expect(router.state.location.pathname).toBe("/cases/6");

    routes["PATCH /cases/6"] = (call) => change(call.body as object);
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Save" })).toBeDisabled());
    await user.click(screen.getByRole("link", { name: "Back to Cases" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/cases"));
  });

  it("does not guess the value of a finding", async () => {
    const { routes, user, calls } = casePage();
    routes["POST /cases/6/close"] = () => ({ status: 200, body: { ...CASE, status: "Closed" } });
    await user.click(await screen.findByRole("button", { name: "Close case" }));
    const dialog = await screen.findByRole("dialog", { name: "Close case C-0006" });
    await user.selectOptions(within(dialog).getByLabelText(/Outcome/), "known_condition");
    const value = within(dialog).getByLabelText("Estimated value of the finding");
    const close = within(dialog).getByRole("button", { name: "Close case" });
    await user.type(value, "42,000");
    expect(within(dialog).getByText(/Write it as 42000/)).toBeVisible();
    await user.click(close);
    await user.clear(value);
    await user.type(value, "-500");
    expect(within(dialog).getByText("The value cannot be below 0.")).toBeVisible();
    await user.click(close);
    expect(calls.some((c) => c.path === "/cases/6/close")).toBe(false);

    await user.clear(value);
    await user.type(value, "1.250,50");
    expect(within(dialog).getByText("Stored as 1,250.5")).toBeVisible();
    await user.click(close);
    await waitFor(() =>
      expect(calls.find((c) => c.path === "/cases/6/close")?.body).toMatchObject({
        value_estimate: 1250.5,
      }),
    );
  });

  it("asks before Escape discards a filled dialog, not an empty one", async () => {
    const { user } = casePage();
    await user.click(await screen.findByRole("button", { name: "Close case" }));
    await screen.findByRole("dialog", { name: "Close case C-0006" });
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    await user.click(screen.getByRole("button", { name: "Close case" }));
    const dialog = await screen.findByRole("dialog", { name: "Close case C-0006" });
    const lessons = within(dialog).getByLabelText("Lessons learned");
    await user.type(lessons, "Seen 9 days early");
    await user.keyboard("{Escape}");
    expect(within(dialog).getByText("Leave without saving?")).toBeVisible();
    await user.click(within(dialog).getByRole("button", { name: "Keep editing" }));
    expect(lessons).toHaveValue("Seen 9 days early");
    await user.keyboard("{Escape}");
    await user.click(within(dialog).getByRole("button", { name: "Leave" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });
});
