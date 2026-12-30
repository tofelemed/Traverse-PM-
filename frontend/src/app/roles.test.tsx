import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { ALERTS, asRole, fakeApi, sessionRoutes } from "../test/fakeApi";
import { renderApp } from "../test/renderApp";
import { can } from "./permissions";
import { menuFor } from "./screens";

function signedInAs(role: string) {
  const routes = sessionRoutes(true);
  routes["GET /auth/me"] = () => ({ status: 200, body: { user: asRole(role), csrf_token: "c" } });
  return routes;
}

const labels = (role: string) => {
  const user = asRole(role);
  return menuFor((p) => can(user, p)).flatMap((g) => g.links.map((l) => l.label));
};

describe("screens follow the role (ARC §9.2)", () => {
  it("leaves out of the menu what the server would refuse", () => {
    const restricted = [
      "Historical data",
      "Ingestion health",
      "Users and access",
      "Retention",
      "Audit log",
    ];
    for (const label of restricted) {
      expect(labels("viewer")).not.toContain(label);
      expect(labels("maintenance")).not.toContain(label);
      expect(labels("administrator")).toContain(label);
    }
    expect(labels("model_engineer")).toContain("Historical data");
    expect(labels("model_engineer")).not.toContain("Audit log");
    expect(labels("viewer")).toEqual(expect.arrayContaining(["Overview", "Alerts", "Cases"]));
  });

  it("says that a page is not part of the role instead of showing empty data", async () => {
    const { calls } = fakeApi(signedInAs("model_engineer"));
    renderApp("/system/audit");
    expect(await screen.findByText(/Your role does not include this page/)).toHaveTextContent(
      "It is available to Administrators.",
    );
    expect(screen.queryByText("No changes match.")).not.toBeInTheDocument();
    expect(calls.filter((c) => c.path.startsWith("/audit"))).toHaveLength(0);
  });

  it("counts an assigned grant only on the user's own work", () => {
    const planner = asRole("maintenance");
    expect(can(planner, "work_on_cases")).toBe(false);
    expect(can(planner, "work_on_cases", true)).toBe(true);
    expect(can(asRole("viewer"), "work_on_cases", true)).toBe(false);
    expect(can(null, "view")).toBe(false);
  });

  it("offers a viewer no alert actions, and an analyst all of them", async () => {
    const alert = { ...ALERTS[0]!, id: 72, severity: "Alert", state: "Active-Unacknowledged" };
    for (const [role, offered] of [
      ["viewer", false],
      ["analyst", true],
    ] as const) {
      const routes = signedInAs(role);
      routes["GET /alerts"] = () => ({ status: 200, body: { items: [alert], next_cursor: null } });
      fakeApi(routes);
      const { unmount } = renderApp("/alerts");
      const table = await screen.findByRole("region", { name: "Alert queue" });
      await within(table).findByRole("button", { name: "Details" });
      for (const name of ["Acknowledge", "Shelve", "Unshelve", "Create case"])
        expect(screen.queryAllByRole("button", { name })).toHaveLength(offered ? 1 : 0);
      expect(screen.queryAllByRole("checkbox", { name: /Select alert/ })).toHaveLength(
        offered ? 1 : 0,
      );
      unmount();
    }
  });
});

describe("case filters", () => {
  it("are kept in the address", async () => {
    const routes = sessionRoutes(true);
    routes["GET /cases"] = () => ({ status: 200, body: [] });
    fakeApi(routes);
    const { router } = renderApp("/cases?status=Investigating&overdue=1");
    const user = userEvent.setup();
    expect(await screen.findByLabelText("Status")).toHaveValue("Investigating");
    expect(screen.getByLabelText("Overdue only")).toBeChecked();
    await user.selectOptions(screen.getByLabelText("Priority"), "P1");
    await user.click(screen.getByLabelText("Overdue only"));
    expect(router.state.location.search).toBe("?status=Investigating&priority=P1");
  });
});
