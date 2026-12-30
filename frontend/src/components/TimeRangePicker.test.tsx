import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useLocation } from "react-router-dom";
import { describe, expect, it } from "vitest";

import { TimeRangePicker } from "./TimeRangePicker";

function Where() {
  return <output data-testid="where">{useLocation().search}</output>;
}

function renderPicker(search = "") {
  render(
    <MemoryRouter initialEntries={[`/assets/6${search}`]}>
      <TimeRangePicker />
      <Where />
    </MemoryRouter>,
  );
  return userEvent.setup();
}

describe("time-range picker", () => {
  it("shows the period with the time zone and keeps a preset in the URL", async () => {
    const user = renderPicker();
    const trigger = screen.getByRole("button", { name: /^Window: last 7 days/ });
    expect(trigger).toHaveTextContent("Window: last 7 days");
    await user.click(trigger);
    await user.click(screen.getByRole("button", { name: "Last 1 hour" }));
    expect(screen.getByTestId("where")).toHaveTextContent("?range=1h");
    expect(screen.getByRole("button", { name: /^Window: last 1 hour/ })).toBeVisible();
  });

  it("takes a custom range and refuses one that ends before it starts", async () => {
    const user = renderPicker();
    await user.click(screen.getByRole("button", { name: /^Window:/ }));
    const from = screen.getByLabelText("From");
    const to = screen.getByLabelText("To");
    await user.clear(from);
    await user.type(from, "2026-11-10T08:00");
    await user.clear(to);
    await user.type(to, "2026-11-09T08:00");
    await user.click(screen.getByRole("button", { name: "Apply" }));
    expect(screen.getByRole("alert")).toHaveTextContent("The end must be after the start.");
    await user.clear(to);
    await user.type(to, "2026-11-12T08:00");
    await user.click(screen.getByRole("button", { name: "Apply" }));
    const search = new URLSearchParams(screen.getByTestId("where").textContent ?? "");
    expect(search.get("range")).toBeNull();
    expect(new Date(search.get("from")!).getTime()).toBe(new Date("2026-11-10T08:00").getTime());
    expect(new Date(search.get("to")!).getTime()).toBe(new Date("2026-11-12T08:00").getTime());
  });
});
