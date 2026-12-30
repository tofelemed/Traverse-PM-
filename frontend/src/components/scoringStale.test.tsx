import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { LiveContext } from "../app/liveContext";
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
});
