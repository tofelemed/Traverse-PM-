import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type { Tag } from "../../api/types";
import { tagOf } from "../../test/answers";
import { type Call, type Handler, fakeApi, unitRoutes } from "../../test/fakeApi";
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
  trip_lo: null,
  trip_hi: null,
  takes_zones: false,
  zone_ab: null,
  zone_bc: null,
  zone_cd: null,
  role: "de_bearing_temp",
};

const saved = (c: Call) => {
  const changes = {
    ...(c.body as Partial<Tag> & { seen?: object; confirm_unit_change?: boolean }),
  };
  delete changes.seen;
  delete changes.confirm_unit_change;
  return { status: 200, body: tagOf(7, { ...TAG, ...changes }) };
};

function open(tag: Tag = TAG, answer: Handler = saved) {
  const { calls } = fakeApi({
    "PATCH /tags/7": answer,
    ...unitRoutes,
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
  const client = new QueryClient();
  const refreshed = vi.spyOn(client, "invalidateQueries");
  render(
    <QueryClientProvider client={client}>
      <EditTagDialog tag={tag} onClose={() => (closed = true)} />
    </QueryClientProvider>,
  );
  return { calls, refreshed, user: userEvent.setup(), closed: () => closed };
}

describe("edit a tag", () => {
  it("sets the DCS alarm and trip limits, blank meaning none", async () => {
    const { calls, refreshed, user, closed } = open();
    await user.type(screen.getByLabelText("Alarm low"), "5");
    await user.type(screen.getByLabelText("Trip high"), "110,5");
    await user.clear(screen.getByLabelText("Alarm high"));
    await user.click(screen.getByRole("button", { name: "Save tag" }));
    await waitFor(() => expect(closed()).toBe(true));
    // Only what was changed, with what it was before.
    expect(calls.find((c) => c.method === "PATCH")!.body).toEqual({
      alarm_lo: 5,
      alarm_hi: null,
      trip_hi: 110.5,
      confirm_unit_change: false,
      seen: { alarm_lo: null, alarm_hi: 95, trip_hi: null },
    });
    expect(refreshed).toHaveBeenCalledWith({ queryKey: ["model-reviews"] }); // it may ask for one
  });

  it("says once that someone else changed the same limit, then replaces it", async () => {
    const changed = "Alarm high was changed meanwhile, to: 90. Save again to replace it.";
    const { calls, user, closed } = open(TAG, (c) =>
      (c.body as { seen?: object }).seen
        ? {
            status: 409,
            body: { code: "changed_meanwhile", title: "Changed", status: 409, detail: changed },
          }
        : saved(c),
    );
    await user.clear(screen.getByLabelText("Alarm high"));
    await user.type(screen.getByLabelText("Alarm high"), "98");
    await user.click(screen.getByRole("button", { name: "Save tag" }));
    expect(await screen.findByText(changed)).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Save tag" }));
    await waitFor(() => expect(closed()).toBe(true));
    expect(calls.filter((c) => c.method === "PATCH").map((c) => c.body)).toEqual([
      { alarm_hi: 98, confirm_unit_change: false, seen: { alarm_hi: 95 } },
      { alarm_hi: 98, confirm_unit_change: false },
    ]);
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

  it("takes vibration zone limits only for a vibration role, rising from A to D", async () => {
    const { calls, user, closed } = open({
      ...TAG,
      unit: "mm/s",
      role: "de_vibration",
      takes_zones: true,
    });
    await user.type(screen.getByLabelText("Zone limit B/C"), "4.5");
    await user.type(screen.getByLabelText("Zone limit C/D"), "4");
    await user.click(screen.getByRole("button", { name: "Save tag" }));
    expect(screen.getByText("The zone limits must rise from A/B to C/D.")).toBeVisible();
    await user.clear(screen.getByLabelText("Zone limit C/D"));
    await user.type(screen.getByLabelText("Zone limit C/D"), "7,1");
    await user.click(screen.getByRole("button", { name: "Save tag" }));
    await waitFor(() => expect(closed()).toBe(true));
    expect(calls.find((c) => c.method === "PATCH")!.body).toMatchObject({
      zone_bc: 4.5,
      zone_cd: 7.1,
    });
  });

  it("offers no zone limits for a temperature", () => {
    open();
    expect(screen.queryByLabelText("Zone limit B/C")).toBeNull();
  });
});
