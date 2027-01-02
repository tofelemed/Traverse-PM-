import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { ALERTS, fakeApi, sessionRoutes } from "../../test/fakeApi";
import { renderApp } from "../../test/renderApp";

const FOULING = {
  model_id: 1,
  asset_code: "K-101",
  asset_type: "centrifugal_compressor",
  version_id: 1,
  at: "2026-10-21T08:15:00Z",
  modes: [],
  cause: {
    mode_id: 4,
    name: "Fouling",
    confirmed: false,
    not_measured: [],
    explains_largest: true,
  },
  largest: null,
};

describe("watch list (ISA-18.2)", () => {
  it("lists warnings apart from alerts, with nothing to acknowledge", async () => {
    const warning = { ...ALERTS[0]!, id: 71, severity: "Warning", state: "Active-Unacknowledged" };
    const alert = { ...ALERTS[0]!, id: 72, severity: "Alert", state: "Active-Unacknowledged" };
    const routes = sessionRoutes(true);
    routes["GET /alerts"] = (call) => ({
      status: 200,
      body: {
        items: call.query.get("severity") === "Warning" ? [warning] : [alert],
        next_cursor: null,
      },
    });
    fakeApi(routes);
    const user = userEvent.setup();
    const { router } = renderApp("/alerts");

    expect(await screen.findByRole("checkbox", { name: "Select alert A-72" })).toBeVisible();
    expect(screen.queryByRole("checkbox", { name: "Select alert A-71" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("checkbox", { name: "Select alert A-72" }));
    expect(screen.getByRole("button", { name: "Acknowledge" })).toBeInTheDocument();

    await user.click(screen.getByRole("tab", { name: "Watch list" }));
    expect(await screen.findByRole("checkbox", { name: "Select alert A-71" })).toBeVisible();
    await waitFor(() => expect(router.state.location.search).toContain("severity=Warning"));
    await user.click(screen.getByRole("checkbox", { name: "Select alert A-71" }));
    expect(screen.queryByRole("button", { name: "Acknowledge" })).not.toBeInTheDocument();
    expect(screen.queryByText("Active · unack")).not.toBeInTheDocument();
  });
});

describe("alerts of one equipment", () => {
  it("are selected as a group while it is closed, each action taking its own alerts", async () => {
    const base = { ...ALERTS[0]!, severity: "Alert" };
    const items = [
      { ...base, id: 81, state: "Active-Acknowledged" },
      { ...base, id: 82, kind: "sensor", tag: "K101.TI1016.PV", state: "Active-Unacknowledged" },
    ];
    const routes = sessionRoutes(true);
    routes["GET /alerts"] = () => ({ status: 200, body: { items, next_cursor: null } });
    routes["POST /alerts/ack"] = () => ({ status: 200, body: [] });
    const { calls } = fakeApi(routes);
    const user = userEvent.setup();
    renderApp("/alerts");

    await user.click(await screen.findByRole("checkbox", { name: "Select the 2 alerts of K-101" }));
    // the unacknowledged one leads, and only it is acknowledged
    expect(screen.getByRole("link", { name: /A-82|K-101/ })).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Acknowledge" }));
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: /^Acknowledge/ }));
    await waitFor(() => {
      const sent = calls.find((c) => c.method === "POST");
      expect(JSON.stringify([sent?.path, sent?.body])).toContain("82");
      expect(JSON.stringify([sent?.path, sent?.body])).not.toContain("81");
    });
  });
});

describe("alerts of equipment in a planned outage", () => {
  it("stay listed, marked as held, without a time to a limit", async () => {
    const held = { ...ALERTS[0]!, severity: "Alert", held_until: "2026-10-25T06:00:00Z" };
    const routes = sessionRoutes(true);
    routes["GET /alerts"] = () => ({ status: 200, body: { items: [held], next_cursor: null } });
    fakeApi(routes);
    renderApp("/alerts");
    const row = (await screen.findByRole("link", { name: "K-101" })).closest("tr")!;
    expect(row).toHaveTextContent("Unacknowledged Held");
    expect(row).not.toHaveTextContent("High");
  });
});

describe("closed alerts", () => {
  it("follow the open ones a page at a time", async () => {
    const alert = (id: number, closed: boolean) => ({
      ...ALERTS[0]!,
      id,
      severity: "Alert",
      state: closed ? "Normal" : "Active-Acknowledged",
      closed_at: closed ? "2026-10-20T08:00:00Z" : null,
    });
    const routes = sessionRoutes(true);
    routes["GET /alerts"] = ({ query }) => {
      const body = !query.get("include_closed")
        ? { items: [alert(1, false)], next_cursor: null }
        : query.get("cursor")
          ? { items: [alert(3, true)], next_cursor: null }
          : { items: [alert(2, true)], next_cursor: "p2" };
      return { status: 200, body };
    };
    const { calls } = fakeApi(routes);
    const user = userEvent.setup();
    renderApp("/alerts?closed=true&group=off&sort=urgency");

    expect(await screen.findByRole("checkbox", { name: "Select alert A-2" })).toBeVisible();
    expect(screen.getByRole("checkbox", { name: "Select alert A-1" })).toBeVisible();
    expect(screen.queryByRole("checkbox", { name: "Select alert A-3" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Show more" }));
    expect(await screen.findByRole("checkbox", { name: "Select alert A-3" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "Show more" })).not.toBeInTheDocument();
    const closed = calls.filter((c) => c.query.get("include_closed"));
    expect(closed.map((c) => c.query.get("sort"))).toEqual([null, null].map(() => "newest"));
  });
});

describe("alerts that ended without a case", () => {
  it("are judged together, and acknowledging one can judge it", async () => {
    const ended = { ...ALERTS[0]!, severity: "Alert", state: "Normal", condition_active: false };
    const routes = sessionRoutes(true);
    routes["GET /alerts"] = (call) => ({
      status: 200,
      body: {
        items:
          call.query.get("to_judge") === "true"
            ? [
                { ...ended, id: 91, cleared_at: "2026-10-21T09:00:00Z" },
                { ...ended, id: 92, cleared_at: "2026-10-21T09:00:00Z" },
              ]
            : [{ ...ended, id: 93, state: "RTN-Unacknowledged", case_id: null }],
        next_cursor: null,
      },
    });
    routes["POST /alerts/judge"] = () => ({ status: 200, body: [] });
    routes["POST /alerts/ack"] = () => ({ status: 200, body: [] });
    const { calls } = fakeApi(routes);
    const user = userEvent.setup();
    renderApp("/alerts");

    await user.click(await screen.findByRole("checkbox", { name: "Select alert A-93" }));
    await user.click(screen.getByRole("button", { name: "Acknowledge" }));
    const ack = await screen.findByRole("dialog");
    await user.selectOptions(within(ack).getByLabelText("What was it?"), "outage");
    await user.click(within(ack).getByRole("button", { name: /^Acknowledge/ }));
    await waitFor(() =>
      expect(calls.find((c) => c.path === "/alerts/ack")?.body).toEqual({
        ids: [93],
        comment: null,
        judgement: "outage",
      }),
    );

    await user.click(screen.getByRole("tab", { name: "To judge" }));
    await user.click(await screen.findByRole("checkbox", { name: "Select all alerts shown" }));
    await user.click(screen.getByRole("button", { name: "Judge" }));
    const judge = await screen.findByRole("dialog", { name: "Judge 2 alerts" });
    await user.click(within(judge).getByRole("button", { name: "Save" }));
    expect(within(judge).getByText("Select what it was.")).toBeVisible();
    await user.selectOptions(within(judge).getByLabelText("What was it?"), "false");
    await user.click(within(judge).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(calls.find((c) => c.path === "/alerts/judge")?.body).toEqual({
        ids: [91, 92],
        judgement: "false",
        comment: null,
      }),
    );
  });
});

describe("the selection and the filters of the list", () => {
  function list() {
    const base = { ...ALERTS[0]!, severity: "Alert" };
    const items = [
      { ...base, id: 72, asset_id: 6, state: "Active-Unacknowledged" },
      { ...base, id: 73, asset_id: 7, asset_code: "P-104A", state: "Active-Acknowledged" },
    ];
    const routes = sessionRoutes(true);
    routes["GET /alerts"] = () => ({ status: 200, body: { items, next_cursor: null } });
    routes["POST /alerts/ack"] = () => ({ status: 200, body: [] });
    return { base, routes, user: userEvent.setup() };
  }

  it("leaves no alert selected that a tile hides", async () => {
    const { routes, user } = list();
    fakeApi(routes);
    renderApp("/alerts");
    await user.click(await screen.findByRole("checkbox", { name: "Select alert A-73" }));
    expect(screen.getByText("1 selected")).toBeVisible();
    await user.click(screen.getByRole("button", { name: /^Unacknowledged/ }));
    expect(screen.queryByText("1 selected")).toBeNull();
    expect(screen.getByLabelText("Priority")).toBeVisible(); // the filters are back
    await user.click(screen.getByRole("button", { name: /^Unacknowledged/ }));
    expect(screen.getByRole("checkbox", { name: "Select alert A-73" })).not.toBeChecked();
  });

  it("marks Open alerts only while the list shows them all, and shows them all on a click", async () => {
    const { routes, user } = list();
    fakeApi(routes);
    const { router } = renderApp("/alerts?priority=P1&closed=true&sort=newest");
    const all = await screen.findByRole("button", { name: /^Open alerts/ });
    expect(all).toHaveAttribute("aria-pressed", "false");
    await user.click(all);
    expect(all).toHaveAttribute("aria-pressed", "true");
    expect(router.state.location.search).toBe("?sort=newest");
  });

  it("acts on the alert whose details are open, in the list or not", async () => {
    const { base, routes, user } = list();
    const other = { ...base, id: 55, state: "RTN-Unacknowledged", condition_active: false };
    routes["GET /alerts/55"] = () => ({ status: 200, body: { ...other, trace: {}, history: [] } });
    const { calls } = fakeApi(routes);
    renderApp("/alerts?alert=55");
    const details = await screen.findByRole("complementary", { name: "Alert A-55" });
    const shelve = await within(details).findByRole("button", { name: "Shelve" });
    expect(shelve).toBeDisabled();
    expect(shelve).toHaveAttribute("title", "Only an active alert can be shelved");
    await user.click(within(details).getByRole("button", { name: "Acknowledge" }));
    const dialog = await screen.findByRole("dialog", { name: "Acknowledge 1 alert" });
    await user.click(within(dialog).getByRole("button", { name: "Acknowledge" }));
    await waitFor(() =>
      expect(calls.find((c) => c.path === "/alerts/ack")?.body).toMatchObject({ ids: [55] }),
    );
  });

  it("names a sensor by its code, and opens a case whose title can be emptied", async () => {
    const { base, routes, user } = list();
    const sensor = { ...base, id: 56, kind: "sensor", tag_id: 9, tag: "K101.TI1012.PV" };
    routes["GET /alerts/56"] = () => ({
      status: 200,
      body: {
        ...sensor,
        trace: { value: 4.2, inputs: { "K101.TI1012.PV": { value: 88, usable: true } } },
        history: [],
      },
    });
    routes["GET /models/1/diagnostics"] = () => ({ status: 200, body: FOULING });
    routes["GET /assets/6/people"] = () => ({ status: 200, body: [] });
    fakeApi(routes);
    renderApp("/alerts?alert=56");
    const details = await screen.findByRole("complementary", { name: "Alert A-56" });
    expect(await within(details).findByText(/\|z\| of TI-1012 4\.2/)).toBeVisible();
    await user.click(within(details).getByRole("button", { name: /Show inputs/ }));
    expect(within(details).getByText("TI-1012")).toBeVisible();
    await user.click(within(details).getByRole("button", { name: "Create case" }));
    const dialog = await screen.findByRole("dialog", { name: "Create case" });
    const title = within(dialog).getByLabelText("Title");
    await waitFor(() => expect(title).toHaveValue("K-101 fouling suspected"));
    await user.clear(title);
    expect(title).toHaveValue("");
    await user.type(title, "Cooler");
    expect(title).toHaveValue("Cooler");
  });
});

describe("a judgement", () => {
  const judged = {
    ...ALERTS[0]!,
    id: 91,
    severity: "Alert",
    state: "Normal",
    condition_active: false,
    closed_at: "2026-10-20T09:00:00Z",
    judgement: "false",
    trace: {},
    history: [],
  };

  it("can be changed", async () => {
    const routes = sessionRoutes(true);
    routes["GET /alerts/91"] = () => ({ status: 200, body: judged });
    routes["POST /alerts/judge"] = () => ({ status: 200, body: [] });
    const { calls } = fakeApi(routes);
    const user = userEvent.setup();
    renderApp("/alerts?alert=91");
    await user.click(await screen.findByRole("button", { name: "Change judgement" }));
    const dialog = await screen.findByRole("dialog", { name: "Change judgement" });
    const what = within(dialog).getByLabelText("What was it?");
    expect(what).toHaveValue("false");
    await user.selectOptions(what, "real");
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(calls.find((c) => c.path === "/alerts/judge")?.body).toMatchObject({
        ids: [91],
        judgement: "real",
      }),
    );
  });

  it("is not offered where the outcome of a case judges", async () => {
    const routes = sessionRoutes(true);
    routes["GET /alerts/91"] = () => ({
      status: 200,
      body: { ...judged, judging_case: "C-0009" },
    });
    fakeApi(routes);
    renderApp("/alerts?alert=91");
    const details = await screen.findByRole("complementary", { name: "Alert A-91" });
    expect(await within(details).findByText("Judged")).toBeVisible();
    expect(within(details).queryByRole("button", { name: /judge/i })).toBeNull();
  });
});
