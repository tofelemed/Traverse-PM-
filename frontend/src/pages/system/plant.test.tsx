import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

import { displayTimeZone, setDisplayTimeZone } from "../../app/timeRange";
import { fakeApi, sessionRoutes } from "../../test/fakeApi";
import { renderApp } from "../../test/renderApp";

afterEach(() => setDisplayTimeZone(null));

describe("plant settings", () => {
  it("shows every time in the plant time zone the administrator chooses", async () => {
    let zone = "Asia/Dubai";
    const { calls } = fakeApi({
      ...sessionRoutes(true),
      "GET /plant/time-zone": () => ({ status: 200, body: { time_zone: zone } }),
      "PUT /plant/time-zone": (c) => {
        zone = (c.body as { time_zone: string }).time_zone;
        return { status: 200, body: { time_zone: zone } };
      },
    });
    renderApp("/system/plant");
    const user = userEvent.setup();
    const select = await screen.findByLabelText("Time zone");
    expect(displayTimeZone()).toBe("Asia/Dubai");
    await user.selectOptions(select, "Europe/Berlin");
    await user.click(screen.getByRole("button", { name: "Save time zone" }));
    await waitFor(() => expect(displayTimeZone()).toBe("Europe/Berlin"));
    expect(calls.find((c) => c.method === "PUT")?.body).toEqual({ time_zone: "Europe/Berlin" });
  });

  it("keeps the currency of the estimated values", async () => {
    let currency: string | null = null;
    const { calls } = fakeApi({
      ...sessionRoutes(true),
      "GET /plant/currency": () => ({ status: 200, body: { currency } }),
      "PUT /plant/currency": (c) => {
        currency = (c.body as { currency: string }).currency;
        return { status: 200, body: { currency } };
      },
    });
    renderApp("/system/plant");
    const user = userEvent.setup();
    await user.selectOptions(await screen.findByLabelText("Currency of estimated values"), "AED");
    await user.click(screen.getByRole("button", { name: "Save currency" }));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Save currency" })).toBeDisabled(),
    );
    expect(calls.find((c) => c.method === "PUT")?.body).toEqual({ currency: "AED" });
  });
});
