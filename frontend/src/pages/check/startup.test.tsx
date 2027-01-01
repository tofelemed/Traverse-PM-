import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import type { Alert, ModelDetail } from "../../api/types";
import { fakeApi } from "../../test/fakeApi";
import { StartupTab } from "./StartupTab";
import { hasStartupRange } from "./startupModel";

const model = (startup?: { starts: number; needed: number }) =>
  ({
    id: 1,
    in_service: { id: 7, version: 1 },
    versions: [{ id: 7, version: 1, metrics: startup ? { startup } : {} }],
  }) as unknown as ModelDetail;

const NOW = "2026-10-21T08:00:00Z";
const EARLIER = "2026-09-02T06:00:00Z";
const point = (after_s: number, median: number) => ({
  after_s,
  median,
  low: median - 2,
  high: median + 2,
  warn_low: median - 5,
  warn_high: median + 5,
});

function open(starts: object[], alert?: Alert) {
  const { calls } = fakeApi({
    "GET /models/1/starts": () => ({
      status: 200,
      body: {
        settle_s: 7200,
        learnt: 9,
        sensors: [
          { tag_id: 3, source_name: "K101.TI3.PV", description: "Bearing", unit: "°C" },
          { tag_id: 4, source_name: "K101.VI4.PV", description: "Vibration", unit: "mm/s" },
        ],
        starts,
      },
    }),
    "GET /models/1/starts/curve": () => ({
      status: 200,
      body: {
        start: NOW,
        settle_s: 7200,
        band: [point(0, 30), point(3600, 50), point(7200, 60)],
        actual: [
          { after_s: 0, value: 31 },
          { after_s: 3600, value: 64 },
        ],
      },
    }),
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <StartupTab model={model({ starts: 9, needed: 5 })} alert={alert} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  const asked = () =>
    calls
      .filter((c) => c.path === "/models/1/starts/curve")
      .map((c) => [c.query.get("at"), c.query.get("tag_id")]);
  return { asked, user: userEvent.setup() };
}

describe("the start-up of a machine", () => {
  it("is shown only for a version that learnt from enough starts", () => {
    expect(hasStartupRange(model({ starts: 9, needed: 5 }))).toBe(true);
    expect(hasStartupRange(model({ starts: 3, needed: 5 }))).toBe(false);
    expect(hasStartupRange(model())).toBe(false);
  });

  it("opens with the start under way and the alert's sensor, over time since the start", async () => {
    const { asked, user } = open(
      [
        { at: NOW, learnt: false, settling: true },
        { at: EARLIER, learnt: true, settling: false },
      ],
      { tag_id: 4 } as Alert,
    );
    await user.click(await screen.findByRole("button", { name: "View data" }));
    expect(asked()).toEqual([[NOW, "4"]]);
    const table = screen.getByRole("table");
    expect(within(table).getByRole("columnheader", { name: "Since the start" })).toBeVisible();
    expect(within(table).getByRole("row", { name: /^1 h 64 50 55 45$/ })).toBeVisible();

    await user.selectOptions(screen.getByLabelText("Start"), EARLIER);
    await user.selectOptions(screen.getByLabelText("Sensor"), "3");
    await waitFor(() => expect(asked().at(-1)).toEqual([EARLIER, "3"]));
  });

  it("says so when there is no start to show", async () => {
    open([]);
    expect(await screen.findByText("No starts in the last 90 days.")).toBeVisible();
  });
});
