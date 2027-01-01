import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { ALERTS, fakeApi, sessionRoutes } from "../../test/fakeApi";
import { renderApp } from "../../test/renderApp";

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
