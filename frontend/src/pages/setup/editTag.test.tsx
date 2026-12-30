import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import type { Tag } from "../../api/types";
import { fakeApi } from "../../test/fakeApi";
import { EditTagDialog } from "./EditTagDialog";

const TAG: Tag = {
  id: 7,
  source: "gw",
  source_name: "P101.TI1.PV",
  asset_id: 1,
  asset_code: "P-101",
  description: "Bearing",
  unit: "°C",
  range_lo: 0,
  range_hi: 150,
  interval_s: 60,
  alarm_lo: null,
  alarm_hi: 95,
  role: "de_bearing_temp",
};

function open(tag: Tag = TAG) {
  const { calls } = fakeApi({
    "PATCH /tags/7": (c) => ({ status: 200, body: { ...TAG, ...(c.body as object) } }),
    "GET /units": () => ({
      status: 200,
      body: [
        {
          code: "temperature",
          name: "Temperature",
          units: [
            { symbol: "°C", name: "degree Celsius" },
            { symbol: "°F", name: "degree Fahrenheit" },
          ],
        },
        { code: "current", name: "Electric current", units: [{ symbol: "A", name: "ampere" }] },
      ],
    }),
    "GET /roles": () => ({
      status: 200,
      body: [
        {
          code: "de_bearing_temp",
          name: "Drive-end bearing temperature",
          quantity: "temperature",
          unit: "°C",
          description: "",
          retired: false,
          types: ["centrifugal_pump"],
        },
      ],
    }),
  });
  let closed = false;
  render(
    <QueryClientProvider client={new QueryClient()}>
      <EditTagDialog tag={tag} onClose={() => (closed = true)} />
    </QueryClientProvider>,
  );
  return { calls, user: userEvent.setup(), closed: () => closed };
}

describe("edit a tag", () => {
  it("sets the DCS alarm limits, blank meaning none", async () => {
    const { calls, user, closed } = open();
    await user.type(screen.getByLabelText("Alarm low (°C)"), "5");
    await user.clear(screen.getByLabelText("Alarm high (°C)"));
    await user.click(screen.getByRole("button", { name: "Save tag" }));
    await waitFor(() => expect(closed()).toBe(true));
    expect(calls.find((c) => c.method === "PATCH")!.body).toMatchObject({
      alarm_lo: 5,
      alarm_hi: null,
      confirm_unit_change: false,
    });
  });

  it("asks to confirm a unit change and sends the confirmation", async () => {
    const { calls, user, closed } = open();
    const unit = screen.getByLabelText("Unit");
    await waitFor(() => expect(screen.getByRole("option", { name: /°F/ })).toBeTruthy());
    // The role measures temperature, so only temperature units are offered.
    expect(screen.queryByRole("option", { name: /ampere/ })).toBeNull();
    await user.selectOptions(unit, "°F");
    await user.click(screen.getByRole("checkbox", { name: /Change the unit from °C to °F/ }));
    await user.click(screen.getByRole("button", { name: "Save tag" }));
    await waitFor(() => expect(closed()).toBe(true));
    expect(calls.find((c) => c.method === "PATCH")!.body).toMatchObject({
      unit: "°F",
      confirm_unit_change: true,
    });
  });

  it("keeps the unit of a tag with history", () => {
    open({ ...TAG, has_history: true });
    const unit = screen.getByLabelText("Unit");
    expect((unit as HTMLSelectElement).disabled).toBe(true);
    expect(screen.getByText(/History is stored in °C, so the unit is fixed/)).toBeTruthy();
  });
});
