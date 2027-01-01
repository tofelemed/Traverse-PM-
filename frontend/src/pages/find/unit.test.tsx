import { screen, waitFor, within } from "@testing-library/react";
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

  it("reads the trends of all its equipment in one request", async () => {
    const routes = sessionRoutes(true);
    const ts = ["2026-10-20T08:00:00Z", "2026-10-21T08:00:00Z"];
    const di = { di: [10, 20], health: [80, 60] };
    routes["GET /models/scores"] = () => ({
      status: 200,
      body: [
        {
          model_id: 1,
          start: ts[0],
          end: ts[1],
          alert_limit: 30,
          raw: true,
          bucket_s: null,
          source: "raw",
          ts,
          min: di,
          max: di,
        },
      ],
    });
    const { calls } = fakeApi(routes);
    renderApp("/units/5");
    const list = await screen.findByRole("region", { name: "Equipment in the unit" });
    await waitFor(() => expect(calls.some((c) => c.path === "/models/scores")).toBe(true));
    expect(
      within(list).getAllByRole("img", { name: /^Deviation Index of/ }).length,
    ).toBeGreaterThan(0);
    const trends = calls.filter((c) => /scores/.test(c.path));
    expect(trends.map((c) => c.path)).toEqual(["/models/scores"]);
    expect(trends[0]!.query.get("under")).toBe("SA-AMM");
    expect(calls.filter((c) => /^\/models\/\d/.test(c.path))).toEqual([]);
    const sensors = calls.find((c) => c.path === "/sensors/health")!;
    expect(sensors.query.get("scope")).toBe("SA-AMM");
  });
});
