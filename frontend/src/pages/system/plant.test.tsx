import { screen, waitFor, within } from "@testing-library/react";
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

describe("what deletes or is not saved yet", () => {
  const item = (kind: string, label: string, days: number) => ({
    kind,
    label,
    days,
    min_days: 30,
    unit: "days" as const,
    note: "",
    size_bytes: null,
  });
  const retention = (days: number) => ({
    raw_months: 24,
    aggregate_months: 60,
    last_run_at: null,
    last_result: null,
    last_removed: null,
    next_run_at: "2026-10-22T02:00:00Z",
    database_bytes: 1e8,
    raw_samples: null,
    items: [item("raw", "Raw samples", days), item("audit", "Audit log", 400)],
  });

  it("asks before a shorter retention period deletes data", async () => {
    const { calls } = fakeApi({
      ...sessionRoutes(true),
      "GET /retention": () => ({ status: 200, body: retention(365) }),
      "PUT /retention": () => ({ status: 200, body: retention(90) }),
    });
    renderApp("/system/retention");
    const user = userEvent.setup();
    const field = await screen.findByLabelText("Raw samples, days");
    await user.clear(field);
    await user.type(field, "90");
    await user.click(screen.getByRole("button", { name: "Save" }));
    const dialog = await screen.findByRole("dialog", { name: "Delete what is older?" });
    expect(dialog).toHaveTextContent(/Raw samples before \d+ \w+ \d{4} will be deleted/);
    expect(dialog).not.toHaveTextContent("Audit log");
    expect(calls.some((c) => c.method === "PUT")).toBe(false);
    await user.click(within(dialog).getByRole("button", { name: "Save and delete" }));
    await waitFor(() =>
      expect(calls.find((c) => c.method === "PUT")?.body).toEqual({
        days: { raw: 90, audit: 400 },
      }),
    );
  });

  it("asks before a changed priority matrix is left", async () => {
    fakeApi({
      ...sessionRoutes(true),
      "GET /priority-matrix": () => ({
        status: 200,
        body: [{ criticality: "A", severity: "Alert", priority: "P1" }],
      }),
    });
    const { router } = renderApp("/admin?tab=priority");
    const user = userEvent.setup();
    await user.selectOptions(
      await screen.findByLabelText("Priority of alert on criticality A"),
      "P2",
    );
    void router.navigate("/admin?tab=plant");
    const dialog = await screen.findByRole("dialog", { name: /without saving/ });
    expect(router.state.location.search).toBe("?tab=priority");
    await user.click(within(dialog).getByRole("button", { name: "Leave" }));
    await waitFor(() => expect(router.state.location.search).toBe("?tab=plant"));
  });
});
