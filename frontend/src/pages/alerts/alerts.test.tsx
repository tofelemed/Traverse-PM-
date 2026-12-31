import { screen, waitFor } from "@testing-library/react";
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
