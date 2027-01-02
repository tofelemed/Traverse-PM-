import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { LiveContext } from "../app/liveContext";
import { assetPage } from "../test/answers";
import { ASSETS, MODELS, fakeApi, sessionRoutes } from "../test/fakeApi";
import { renderApp } from "../test/renderApp";
import { ScoringStale } from "./ScoringStale";

function show(lastCycle: Date | null) {
  return render(
    <LiveContext.Provider value={{ status: "live", lastCycle }}>
      <ScoringStale />
    </LiveContext.Provider>,
  );
}

describe("scoring stopped", () => {
  it("says so, with when, once no cycle has come for ten minutes", () => {
    show(new Date(Date.now() - 11 * 3_600_000));
    expect(screen.getByRole("alert")).toHaveTextContent("Scoring has stopped.");
    expect(screen.getByRole("alert")).toHaveTextContent("11 h ago");
  });

  it("stays quiet while cycles arrive, or before any", () => {
    const { container } = show(new Date(Date.now() - 2 * 60_000));
    expect(container).toBeEmptyDOMElement();
    expect(show(null).container).toBeEmptyDOMElement();
  });

  it.each([
    "/fleet",
    "/units",
    "/units/5",
    "/equipment",
    "/assets/6",
    "/alerts",
    "/sensors",
    "/models",
    "/setup/plant?view=list",
  ])("is said on %s, which shows a state", async (path) => {
    fakeApi({
      ...sessionRoutes(true),
      "GET /assets/6": () => ({ status: 200, body: assetPage(ASSETS.find((a) => a.id === 6)!) }),
      "GET /assets/6/loops": () => ({ status: 200, body: { loops: [], instruments: [] } }),
      "GET /models/1": () => ({
        status: 200,
        body: { ...MODELS[0], versions: [], alert_rules: [], approval_required: false },
      }),
    });
    renderApp(path);
    expect(await screen.findByText("Scoring has stopped.")).toBeVisible();
    expect(screen.getAllByText("Scoring has stopped.")).toHaveLength(1);
  });
});
