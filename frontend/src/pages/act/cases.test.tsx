import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import type { CaseSummary } from "../../api/cases";
import { CASE } from "../../test/answers";
import { fakeApi, sessionRoutes } from "../../test/fakeApi";
import { renderApp } from "../../test/renderApp";

const one = (id: number): CaseSummary => ({
  id,
  number: `C-${String(id).padStart(4, "0")}`,
  title: `Case ${id}`,
  status: "Open",
  priority: "P2",
  asset_id: 6,
  asset_code: "K-101",
  asset_path: "",
  assignee_id: null,
  assignee: null,
  due: null,
  overdue: false,
  outcome: null,
  alert_ids: [],
  review_requested: false,
  created_at: "2026-10-20T08:00:00Z",
  updated_at: "2026-10-20T08:00:00Z",
  closed_at: null,
  lead_days: null,
  limit_at: null,
  act_by: null,
});

function casesPage(path = "/cases") {
  const routes = sessionRoutes(true);
  routes["GET /cases"] = ({ query }) => ({
    status: 200,
    body: query.get("q")
      ? { items: [one(7)], next_cursor: null, total: 1 }
      : query.get("cursor")
        ? { items: [one(3)], next_cursor: null, total: 3 }
        : { items: [one(1), one(2)], next_cursor: "p2", total: 3 },
  });
  routes["GET /cases/totals"] = () => ({
    status: 200,
    body: { total: 240, open: 31, action_required: 12, overdue: 5, closed_30d: 9 },
  });
  routes["POST /cases/failures"] = () => ({ status: 201, body: { ...CASE, ...one(8) } });
  routes["GET /cases/8"] = () => ({ status: 404, body: { status: 404, title: "Not found" } });
  routes["GET /cases/8/people"] = () => ({ status: 200, body: [] });
  const api = fakeApi(routes);
  return { ...api, routes, user: userEvent.setup(), ...renderApp(path) };
}

const asked = (calls: { path: string; query: URLSearchParams }[]) =>
  calls.filter((c) => c.path === "/cases").map((c) => c.query);

describe("the case list", () => {
  it("counts all cases and loads the next ones on demand", async () => {
    const { user } = casesPage();
    expect(await screen.findByRole("link", { name: "C-0001" })).toBeVisible();
    const totals = screen.getByRole("region", { name: "Case totals" });
    expect(await within(totals).findByText("31")).toBeVisible();
    expect(screen.getByText("3 of 240 cases")).toBeVisible();
    expect(screen.getByText("2 of 3")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Show more" }));
    expect(await screen.findByRole("link", { name: "C-0003" })).toBeVisible();
    expect(screen.getByRole("link", { name: "C-0001" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "Show more" })).not.toBeInTheDocument();
  });

  it("lets the server search, once the typing stops", async () => {
    const { user, calls } = casesPage();
    await screen.findByRole("link", { name: "C-0001" });
    await user.type(screen.getByRole("searchbox", { name: "Find" }), "bearing");
    expect(await screen.findByRole("link", { name: "C-0007" })).toBeVisible();
    expect(screen.queryByRole("link", { name: "C-0001" })).not.toBeInTheDocument();
    const searches = asked(calls)
      .map((q) => q.get("q"))
      .filter(Boolean);
    expect(searches.at(-1)).toBe("bearing");
    expect(searches.length).toBeLessThan(4);
  });

  it("sends the filters of the address, and leaves out what is none", async () => {
    const { calls, user, router } = casesPage("/cases?status=Closed&overdue=1&priority=P9");
    await screen.findByRole("link", { name: "C-0001" });
    const [first] = asked(calls);
    expect(first!.get("status")).toBe("Closed");
    expect(first!.get("overdue")).toBe("true");
    expect(first!.has("priority")).toBe(false);
    await user.click(screen.getByRole("button", { name: "Clear" }));
    await waitFor(() => expect(asked(calls).at(-1)!.has("status")).toBe(false));
    expect(router.state.location.search).toBe("");
  });

  it("writes the due day as the rest of the application does", async () => {
    const { routes, client } = casesPage();
    routes["GET /cases"] = () => ({
      status: 200,
      body: { items: [{ ...one(1), due: "2026-12-04" }], next_cursor: null, total: 1 },
    });
    await client.invalidateQueries({ queryKey: ["cases"] });
    expect(await screen.findByRole("cell", { name: "4 Dec" })).toBeVisible();
  });

  it("takes a failure that no alert announced", async () => {
    const { user, calls } = casesPage();
    await user.click(await screen.findByRole("button", { name: "Report a failure" }));
    const dialog = await screen.findByRole("dialog", { name: "Report a failure" });
    await user.click(within(dialog).getByRole("button", { name: "Create case" }));
    expect(within(dialog).getByText("Enter when it failed.")).toBeVisible();
    expect(calls.some((c) => c.method === "POST")).toBe(false);
    await user.selectOptions(within(dialog).getByLabelText(/Equipment/), "K-101");
    await user.type(within(dialog).getByLabelText(/Failed at/), "2026-10-20T07:30");
    await user.click(within(dialog).getByRole("button", { name: "Create case" }));
    await waitFor(() =>
      expect(calls.find((c) => c.path === "/cases/failures")?.body).toMatchObject({
        asset: "K-101",
        title: null,
      }),
    );
  });
});
