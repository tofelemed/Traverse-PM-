import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import { Chart } from "./Chart";
import { ChartControls, ChartGroup, EventList } from "./ChartGroup";
import { type ChartEvent, useChartGroup } from "./chartModel";

const H = 3_600_000;
const from = Date.parse("2026-11-20T00:00:00Z");
const to = from + 48 * H;
const points: [number, number | null][] = Array.from({ length: 49 }, (_, i) => [
  from + i * H,
  i < 30 ? 5 : 30,
]);
const events: ChartEvent[] = [
  { t: from + 30 * H, kind: "alert", title: "A-1 Deviation Index", href: "/alerts?alert=1" },
  { t: from + 40 * H, kind: "case-open", title: "C-0001 Bearing", href: "/cases/1" },
];

function Grouped() {
  const group = useChartGroup()!;
  return (
    <>
      <ChartControls group={group} />
      <Chart
        from={from}
        to={to}
        label="Deviation Index"
        unit="%"
        events={events}
        series={[{ points, cls: "pv", name: "Deviation Index", unit: "%" }]}
      />
      <Chart from={from} to={to} label="Health" series={[{ points, cls: "s4", name: "Health" }]} />
      <EventList group={group} events={events} />
    </>
  );
}

describe("interactive chart", () => {
  it("is read from the keyboard: the cursor's values, zones and events", async () => {
    render(
      <MemoryRouter>
        <Chart
          from={from}
          to={to}
          label="Deviation Index"
          unit="%"
          zones={[
            { lo: 0, hi: 15, tone: "neutral", label: "Healthy" },
            { lo: 15, hi: 1e9, tone: "danger", label: "Alert" },
          ]}
          events={events}
          series={[{ points, cls: "pv", name: "Deviation Index", unit: "%" }]}
        />
      </MemoryRouter>,
    );
    const user = userEvent.setup();
    const cursor = screen.getByRole("slider", { name: /Deviation Index: interactive chart/ });
    cursor.focus();
    await user.keyboard("{End}");
    expect(cursor).toHaveAttribute(
      "aria-valuetext",
      expect.stringContaining("Deviation Index 30 %"),
    );
    expect(cursor).toHaveAttribute("aria-valuetext", expect.stringContaining("Alert"));
    await user.keyboard("{Home}");
    expect(cursor).toHaveAttribute("aria-valuetext", expect.stringContaining("Healthy"));
  });

  it("reads out excluded periods and bad data at the cursor", async () => {
    render(
      <MemoryRouter>
        <Chart
          from={from}
          to={to}
          label="Bearing temperature"
          hatched={[{ from: to - 2 * H, to, reason: "Not used in scoring: Failure, stale" }]}
          faults={[{ from: to - 2 * H, to, reason: "Failure, stale" }]}
          series={[{ points, cls: "pv1", name: "Actual" }]}
        />
      </MemoryRouter>,
    );
    const cursor = screen.getByRole("slider", { name: /Bearing temperature: interactive/ });
    cursor.focus();
    await userEvent.setup().keyboard("{End}");
    const text = cursor.getAttribute("aria-valuetext")!;
    expect(text).toContain("Not used in scoring: Failure, stale");
    expect(text).toContain("Bad data: Failure, stale");
    expect(document.querySelectorAll("svg .fault")).toHaveLength(1);
  });

  it("says that there is no data instead of an empty frame", () => {
    render(
      <MemoryRouter>
        <Chart from={from} to={to} label="Flow" series={[{ points: [], cls: "pv1" }]} />
      </MemoryRouter>,
    );
    expect(screen.getAllByText("No data")).toHaveLength(1);
  });

  it("zooms with the buttons and the keyboard, and resets", async () => {
    render(
      <MemoryRouter>
        <Chart from={from} to={to} label="Flow" series={[{ points, cls: "pv1" }]} />
      </MemoryRouter>,
    );
    const user = userEvent.setup();
    const cursor = screen.getByRole("slider", { name: /Flow: interactive chart/ });
    const span = () =>
      Number(cursor.getAttribute("aria-valuemax")) - Number(cursor.getAttribute("aria-valuemin"));
    expect(span()).toBe(48 * H);
    await user.click(screen.getByRole("button", { name: "Zoom in" }));
    expect(span()).toBe(24 * H);
    cursor.focus();
    await user.keyboard("+");
    expect(span()).toBe(12 * H);
    await user.click(screen.getByRole("button", { name: "Reset zoom" }));
    expect(span()).toBe(48 * H);
  });

  it("shows its numbers as a table", async () => {
    render(
      <MemoryRouter>
        <Chart
          from={from}
          to={to}
          label="Flow"
          series={[{ points: points.slice(0, 3), cls: "pv1", name: "Flow", unit: "m³/h" }]}
        />
      </MemoryRouter>,
    );
    await userEvent.setup().click(screen.getByRole("button", { name: "View data" }));
    const table = screen.getByRole("table", { name: "Flow" });
    expect(within(table).getByRole("columnheader", { name: "Flow (m³/h)" })).toBeInTheDocument();
    expect(within(table).getAllByRole("row")).toHaveLength(4);
  });

  it("zooms every chart of a group together and lists what happened in the window", async () => {
    render(
      <MemoryRouter>
        <ChartGroup from={from} to={to}>
          <Grouped />
        </ChartGroup>
      </MemoryRouter>,
    );
    const user = userEvent.setup();
    const [di, health] = screen.getAllByRole("slider");
    await user.click(screen.getByRole("button", { name: "Zoom in" }));
    for (const s of [di!, health!])
      expect(
        Number(s.getAttribute("aria-valuemax")) - Number(s.getAttribute("aria-valuemin")),
      ).toBe(24 * H);
    // The window is now 12 h to 36 h: the alert at 30 h is in it, the case at 40 h is not.
    const list = screen.getByText(/Events in this period/).closest("details")!;
    expect(within(list).getByText("(1)")).toBeInTheDocument();
    expect(within(list).getByRole("link", { name: "A-1 Deviation Index" })).toHaveAttribute(
      "href",
      "/alerts?alert=1",
    );
    await user.click(screen.getByRole("button", { name: "Reset zoom" }));
    expect(within(list).getByText("(2)")).toBeInTheDocument();
  });
});
