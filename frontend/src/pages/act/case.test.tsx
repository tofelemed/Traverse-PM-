import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { CASE, NO_SCORES, assetPage } from "../../test/answers";
import { ASSETS, fakeApi, sessionRoutes } from "../../test/fakeApi";
import { renderApp } from "../../test/renderApp";
import { NO_DETAILS } from "../../app/work";

const REFUSED = { status: 503, body: { status: 503, title: "The server is restarting" } };

function casePage() {
  const routes = sessionRoutes(true);
  const stored = { now: CASE };
  /** What the server does with a change. */
  const change = (next: object) => {
    const { seen, ...changed } = next as { seen?: unknown }; // what the sender had read
    void seen;
    stored.now = { ...stored.now, ...changed };
    return { status: 200, body: stored.now };
  };
  routes["GET /cases/6"] = () => ({ status: 200, body: stored.now });
  routes["GET /cases/6/people"] = () => ({ status: 200, body: [] });
  routes["GET /cases/6/effect"] = () => ({
    status: 200,
    body: {
      first_done: null,
      last_done: null,
      until: "2026-10-21T08:00:00Z",
      models: [],
      active_alerts: [],
      watch_h: 24,
    },
  });
  routes["GET /assets/6"] = () => ({
    status: 200,
    body: assetPage(ASSETS.find((a) => a.id === 6)!),
  });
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
    routes["POST /cases/6/activities"] = () => ({
      ...change({ updated_at: "2026-10-21T08:00:00Z", priority: "P1" }),
      status: 201,
    });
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
    routes["GET /plant/currency"] = () => ({ status: 200, body: { currency: "AED" } });
    routes["POST /cases/6/close"] = () => ({ status: 200, body: { ...CASE, status: "Closed" } });
    await user.click(await screen.findByRole("button", { name: "Close case" }));
    const dialog = await screen.findByRole("dialog", { name: "Close case C-0006" });
    await user.selectOptions(within(dialog).getByLabelText(/Outcome/), "true_finding");
    await user.selectOptions(within(dialog).getByLabelText(/Confirmed failure mode/), "other");
    await user.type(within(dialog).getByLabelText(/What was found/), "Cracked impeller");
    const value = await within(dialog).findByLabelText("Estimated value, AED");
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
        confirmed_mode_id: null,
        mode_other: "Cracked impeller",
        value_estimate: 1250.5,
        value_basis: "Avoided unplanned downtime",
        lessons: null,
      }),
    );
  });

  it("says what an action takes, and shows the past cases three at a time", async () => {
    const { change, routes, user } = casePage();
    const similar = [9, 8, 7, 5].map((id) => ({
      id,
      number: `C-000${id}`,
      asset_id: 6,
      asset_code: "K-101",
      closed_at: "2026-09-01T08:00:00Z",
      found: "Bearing wear",
      lessons: `Lesson ${id}`,
    }));
    routes["GET /cases/similar"] = () => ({ status: 200, body: similar });
    change({
      actions: [
        {
          id: 1,
          description: "Replace the bearing",
          owner_id: null,
          owner: null,
          due: null,
          status: "open",
          by: "Maintenance",
          needs: "Stopped",
          parts: "Bearings",
          hours: 6,
          created_at: "2026-10-20T08:00:00Z",
          done_at: null,
        },
      ],
    });
    const actions = await screen.findByRole("region", { name: "Actions" });
    expect(actions).toHaveTextContent("Maintenance, stopped, 6 h. Parts: bearings");
    const panel = await screen.findByRole("region", { name: "Similar past cases" });
    expect(within(panel).getByRole("link", { name: "C-0009" })).toHaveAttribute("href", "/cases/9");
    expect(within(panel).queryByText("Lesson 5")).toBeNull();
    await user.click(within(panel).getByRole("button", { name: "Show more" }));
    expect(within(panel).getByText("Lesson 5")).toBeVisible();
  });

  it("offers the tasks of a likely mode until the case has them", async () => {
    const { change, routes, user } = casePage();
    const mode = {
      id: 4,
      asset_type: "centrifugal_compressor",
      code: "bearing_wear",
      name: "Bearing wear",
      version: 1,
      iso_code: null,
      description: "",
      symptoms: [],
      tasks: [{ ...NO_DETAILS, description: "Inspect the bearing" }],
      comment: "",
      updated_at: "2026-10-01T00:00:00Z",
      updated_by: null,
      retired_at: null,
    };
    routes["GET /library"] = () => ({ status: 200, body: [mode, { ...mode, id: 5, tasks: [] }] });
    const likely = { name: "Bearing wear", score: 80, insufficient_evidence: false };
    change({
      snapshot: {
        ...CASE.snapshot,
        models: [
          {
            diagnosis: [
              { ...likely, mode_id: 4 },
              { ...likely, mode_id: 5, name: "Fouling" }, // has no task to add
            ],
          },
        ],
      },
    });
    const action = {
      ...NO_DETAILS,
      id: 1,
      description: "Inspect the bearing",
      owner_id: null,
      owner: null,
      due: null,
      status: "open",
      created_at: "2026-10-20T08:00:00Z",
      done_at: null,
    };
    routes["POST /cases/6/tasks"] = () => change({ actions: [action] });
    const offer = await screen.findByRole("button", { name: "Add tasks of Bearing wear" });
    expect(screen.queryByRole("button", { name: "Add tasks of Fouling" })).toBeNull();
    await user.click(offer);
    const actions = screen.getByRole("region", { name: "Actions" });
    expect(await within(actions).findByText(/Inspect the bearing/)).toBeVisible();
    expect(screen.queryByRole("button", { name: /^Add tasks of/ })).toBeNull();
  });

  it("shows a case without an owner and a date in plain words", async () => {
    const { change } = casePage();
    change({
      status: "Action required",
      actions: [
        {
          id: 1,
          description: "Check the seal",
          owner_id: null,
          owner: null,
          due: null,
          status: "open",
          created_at: "2026-10-20T08:00:00Z",
          done_at: null,
        },
      ],
    });
    expect(await screen.findByText(/No owner, no due date/)).toBeVisible();
  });

  it("shows whether the work helped, and warns before closing too early", async () => {
    const done = {
      id: 1,
      description: "Clean the cooler",
      owner_id: null,
      owner: null,
      due: null,
      created_at: "2026-10-20T08:00:00Z",
    };
    const { change, client, routes, user, calls } = casePage();
    const refreshed = vi.spyOn(client, "invalidateQueries");
    change({ actions: [{ ...done, status: "done", done_at: "2026-10-24T08:00:00Z" }] });
    routes["GET /cases/6/effect"] = () => ({
      status: 200,
      body: {
        first_done: "2026-10-24T08:00:00Z",
        last_done: "2026-10-24T08:00:00Z",
        until: "2026-10-24T18:00:00Z",
        models: [{ model_id: 3, model: "K-101", before: 23.44, after: 4.06, running_h: 9.5 }],
        active_alerts: [31],
        watch_h: 24,
      },
    });
    routes["GET /models/3/scores"] = () => ({
      status: 200,
      body: NO_SCORES,
    });
    routes["POST /cases/6/close"] = () => ({ status: 200, body: { ...CASE, status: "Closed" } });
    const panel = await screen.findByRole("region", {
      name: "Deviation before and after the work",
    });
    expect(panel).toHaveTextContent("Median 23.4 % before, 4.1 % after 9 running hours");

    await user.click(screen.getByRole("button", { name: "Close case" }));
    const dialog = await screen.findByRole("dialog", { name: "Close case C-0006" });
    expect(within(dialog).getByRole("status")).toHaveTextContent(
      "A-31 is still active. Only 9 running hours since the last action; 24 show whether the work held.",
    );
    await user.selectOptions(within(dialog).getByLabelText(/Outcome/), "true_finding");
    await user.selectOptions(within(dialog).getByLabelText(/Confirmed failure mode/), "other");
    await user.type(within(dialog).getByLabelText(/What was found/), "Fouling");
    await user.click(within(dialog).getByLabelText("The work avoided a failure"));
    await user.click(within(dialog).getByRole("button", { name: "Close case" }));
    await waitFor(() =>
      expect(calls.find((c) => c.path === "/cases/6/close")?.body).toMatchObject({ avoided: true }),
    );
    // A finding leaves a maintenance entry, and its dates mark the trends.
    await waitFor(() => expect(refreshed).toHaveBeenCalledWith({ queryKey: ["maintenance"] }));
  });

  it("says it plainly when the machine has hardly run since the work", async () => {
    const { routes, user } = casePage();
    routes["GET /cases/6/effect"] = () => ({
      status: 200,
      body: {
        first_done: "2026-10-24T08:00:00Z",
        last_done: "2026-10-24T08:00:00Z",
        until: "2026-10-24T08:20:00Z",
        models: [{ model_id: 3, model: "K-101", before: 23.44, after: null, running_h: 0.3 }],
        active_alerts: [],
        watch_h: 24,
      },
    });
    await user.click(await screen.findByRole("button", { name: "Close case" }));
    const dialog = await screen.findByRole("dialog", { name: "Close case C-0006" });
    expect(await within(dialog).findByRole("status")).toHaveTextContent(
      /^Less than 1 running hour since the last action; 24 show whether the work held\.$/,
    );
  });

  it("closes a reported failure as a finding, with the time it was reported", async () => {
    const { change, routes, user, calls } = casePage();
    change({ alert_ids: [], functional_failure_at: "2026-10-20T07:30:12Z" });
    routes["POST /cases/6/close"] = () => ({ status: 200, body: { ...CASE, status: "Closed" } });
    expect(await screen.findByText("No alert announced this failure.")).toBeVisible();
    expect(screen.queryByRole("region", { name: "Similar past cases" })).toBeNull();
    await user.click(screen.getByRole("button", { name: "Close case" }));
    const dialog = await screen.findByRole("dialog", { name: "Close case C-0006" });
    expect(within(dialog).getByLabelText(/Outcome/)).toBeDisabled();
    expect(within(dialog).queryByLabelText("The work avoided a failure")).not.toBeInTheDocument();
    await user.selectOptions(within(dialog).getByLabelText(/Confirmed failure mode/), "other");
    await user.type(within(dialog).getByLabelText(/What was found/), "Seal burst");
    await user.click(within(dialog).getByRole("button", { name: "Close case" }));
    await waitFor(() =>
      expect(calls.find((c) => c.path === "/cases/6/close")?.body).toMatchObject({
        outcome: "true_finding",
        functional_failure_at: "2026-10-20T07:30:12Z",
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
