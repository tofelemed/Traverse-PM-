import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { ALERTS, asRole, fakeApi, sessionRoutes } from "../test/fakeApi";
import { renderApp } from "../test/renderApp";
import { can } from "./permissions";
import { menuFor, startOf } from "./screens";
import { findScreen } from "./useScreen";

function signedInAs(role: string) {
  const routes = sessionRoutes(true);
  routes["GET /auth/me"] = () => ({ status: 200, body: { user: asRole(role), csrf_token: "c" } });
  return routes;
}

const labels = (role: string) => {
  return menuFor(asRole(role)).flatMap((g) => g.links.map((l) => l.label));
};

describe("screens follow the role (ARC §9.2)", () => {
  it("shows each role the modules of its work", () => {
    const monitor = ["Overview", "Units", "Equipment", "Alerts", "Sensor health"];
    const everyone = [...monitor, "Cases", "Action plan", "Performance"];
    const analyst = [...everyone, "Models", "Reviews and approvals", "Failure modes"];
    const engineer = [
      ...analyst,
      "Setup checklist",
      "Plant and equipment",
      "Equipment library",
      "Tags and mapping",
      "Historical data",
      "Live data",
    ];
    expect(labels("viewer")).toEqual(everyone);
    expect(labels("manager")).toEqual(everyone);
    expect(labels("operator")).toEqual([...monitor, "Cases", "Action plan"]);
    expect(labels("maintenance")).toEqual(everyone);
    expect(labels("analyst")).toEqual(analyst);
    expect(labels("model_engineer")).toEqual(engineer);
    expect(labels("administrator")).toEqual([...engineer, "Administration"]);
  });

  it("puts nothing in a role's menu that the server would refuse", () => {
    for (const role of [
      "viewer",
      "operator",
      "manager",
      "maintenance",
      "analyst",
      "model_engineer",
    ]) {
      const user = asRole(role);
      for (const link of menuFor(user).flatMap((g) => g.links)) {
        const needs = findScreen(link.to)!.needs;
        expect(!needs || can(user, needs), `${role}: ${link.label}`).toBe(true);
      }
    }
  });

  it("starts each role on the page of its first question", () => {
    const starts = ["operator", "manager", "maintenance", "analyst", "model_engineer", "viewer"];
    expect(starts.map((r) => startOf(asRole(r)))).toEqual([
      "/units",
      "/performance",
      "/actions",
      "/fleet",
      "/reviews",
      "/fleet",
    ]);
    const both = asRole("operator");
    both.roles.push({ role: "analyst", scope_asset_id: 5 });
    expect(startOf(both)).toBe("/fleet");
  });

  it("lets an operator add an observation to an alert, and acknowledge it", async () => {
    const routes = signedInAs("operator");
    const alert = ALERTS[0]!;
    routes[`GET /alerts/${alert.id}`] = () => ({
      status: 200,
      body: { ...alert, trace: {}, history: [] },
    });
    routes[`POST /alerts/${alert.id}/observations`] = () => ({ status: 200, body: [alert] });
    const { calls } = fakeApi(routes);
    renderApp(`/alerts?alert=${alert.id}`);
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Observation"), "Seal is dripping{Enter}");
    expect(calls.find((c) => c.method === "POST")?.body).toEqual({ text: "Seal is dripping" });
    expect(screen.getAllByRole("button", { name: "Acknowledge" })).not.toHaveLength(0);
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

  it("offers a viewer no alert actions, an operator all but a case, and an analyst all", async () => {
    const alert = { ...ALERTS[0]!, id: 72, severity: "Alert", state: "Active-Unacknowledged" };
    for (const [role, offered] of [
      ["viewer", []],
      ["operator", ["Acknowledge", "Shelve", "Unshelve"]],
      ["analyst", ["Acknowledge", "Shelve", "Unshelve", "Create case"]],
    ] as const) {
      const routes = signedInAs(role);
      routes["GET /alerts"] = () => ({ status: 200, body: { items: [alert], next_cursor: null } });
      fakeApi(routes);
      const { unmount } = renderApp("/alerts");
      const table = await screen.findByRole("region", { name: "Alert queue" });
      await within(table).findByRole("button", { name: "Details of alert A-72" });
      // the actions appear for the rows that are selected, so a viewer has nothing to select
      const box = screen.queryByRole("checkbox", { name: /Select alert/ });
      expect(box !== null).toBe(offered.length > 0);
      if (box) await userEvent.click(box);
      for (const name of ["Acknowledge", "Shelve", "Unshelve", "Create case"])
        expect(screen.queryAllByRole("button", { name })).toHaveLength(
          (offered as readonly string[]).includes(name) ? 1 : 0,
        );
      unmount();
    }
  });
});

describe("case filters", () => {
  it("are kept in the address", async () => {
    const routes = sessionRoutes(true);
    routes["GET /cases"] = () => ({
      status: 200,
      body: { items: [], next_cursor: null, total: 0 },
    });
    fakeApi(routes);
    const { router } = renderApp("/cases?status=Investigating&overdue=1");
    const user = userEvent.setup();
    expect(await screen.findByLabelText("Status")).toHaveValue("Investigating");
    expect(screen.getByLabelText("Overdue")).toBeChecked();
    await user.selectOptions(screen.getByLabelText("Priority"), "P1");
    await user.click(screen.getByLabelText("Overdue"));
    expect(router.state.location.search).toBe("?status=Investigating&priority=P1");
  });
});
