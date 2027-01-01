import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { fakeApi, sessionRoutes } from "../../test/fakeApi";
import { renderApp } from "../../test/renderApp";

describe("unit page", () => {
  it("has one way back and no other navigation", async () => {
    fakeApi(sessionRoutes(true));
    renderApp("/units/5");
    const main = await screen.findByRole("main");
    await within(main).findByRole("heading", { level: 1, name: "Ammonia unit" });
    expect(within(main).getAllByRole("link", { name: /^Back to/ })).toHaveLength(1);
    expect(within(main).getByRole("link", { name: "Back to Units" })).toBeInTheDocument();
    expect(within(main).queryByRole("navigation")).not.toBeInTheDocument();
  });

  it("does not claim zero alerts before they are read", async () => {
    const routes = sessionRoutes(true);
    routes["GET /alerts"] = () => "waiting";
    fakeApi(routes);
    renderApp("/units/5");
    const figures = await screen.findByRole("region", { name: "Unit summary" });
    expect(within(figures).getByText("Open alerts").parentElement).toHaveTextContent(
      "Open alerts…",
    );
  });
});
