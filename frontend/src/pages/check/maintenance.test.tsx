import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { RouterProvider, createMemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import type { Maintenance } from "../../api/maintenance";
import { chartEvents } from "../../app/chartEvents";
import { leftOut, maintenanceProblems, normalSince } from "../../app/maintenance";
import { ME_KEY } from "../../app/queryClient";
import { ADMIN, fakeApi } from "../../test/fakeApi";
import { MaintenanceTab } from "./MaintenanceTab";

const REPAIR: Maintenance = {
  id: 1,
  kind: "repair",
  start_at: "2026-09-10T08:00:00Z",
  end_at: "2026-09-11T08:00:00Z",
  fault_from: "2026-09-07T08:00:00Z",
  new_baseline: false,
  description: "Bearing temperature rising",
  case_id: 4,
  case_number: "C-0004",
  recorded_by: null,
};
const OVERHAUL: Maintenance = {
  ...REPAIR,
  id: 2,
  kind: "overhaul",
  start_at: "2026-08-01T08:00:00Z",
  end_at: "2026-08-10T08:00:00Z",
  fault_from: null,
  new_baseline: true,
  case_id: null,
  case_number: null,
};
const day = (text: string) => Date.parse(`${text}T08:00:00Z`);

function renderTab(work: Maintenance[], user = ADMIN) {
  let listed = work;
  const { calls } = fakeApi({
    "GET /assets/6/maintenance": () => ({ status: 200, body: listed }),
    "POST /assets/6/maintenance": () => ({ status: 201, body: REPAIR }),
    "PUT /maintenance/1": () => ({ status: 200, body: REPAIR }),
    "DELETE /maintenance/1": () => {
      listed = listed.filter((w) => w.id !== 1);
      return { status: 204 };
    },
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  client.setQueryData(ME_KEY, user);
  const tab = <MaintenanceTab assetId={6} code="K-101" />;
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={createMemoryRouter([{ path: "/", element: tab }])} />
    </QueryClientProvider>,
  );
  return { calls, user: userEvent.setup() };
}

describe("maintenance and the training of models", () => {
  it("leaves out from the fault to the end of the work", () => {
    expect(leftOut([REPAIR], day("2026-09-01"), day("2026-10-01"))).toEqual([
      { from: day("2026-09-07"), to: day("2026-09-11") },
    ]);
  });

  it("leaves out everything before work that changed what is normal", () => {
    expect(leftOut([REPAIR, OVERHAUL], day("2026-07-01"), day("2026-10-01"))).toEqual([
      { from: day("2026-07-01"), to: day("2026-08-10") },
      { from: day("2026-09-07"), to: day("2026-09-11") },
    ]);
    expect(normalSince([REPAIR, OVERHAUL])).toBe(day("2026-08-10"));
  });

  it("joins overlapping work, and takes work under way to the end", () => {
    const open = { ...REPAIR, start_at: "2026-09-10T12:00:00Z", end_at: null, fault_from: null };
    expect(leftOut([REPAIR, open], day("2026-09-01"), day("2026-10-01"))).toEqual([
      { from: day("2026-09-07"), to: day("2026-10-01") },
    ]);
  });

  it("names what is wrong with an entry", () => {
    expect(maintenanceProblems({ ...REPAIR, kind: "other", description: " " })).toHaveProperty(
      "description",
    );
    expect(maintenanceProblems({ ...REPAIR, end_at: "2026-09-09T08:00:00Z" })).toHaveProperty(
      "end_at",
    );
    expect(maintenanceProblems({ ...REPAIR, fault_from: "2026-09-10T09:00:00Z" })).toHaveProperty(
      "fault_from",
    );
    expect(maintenanceProblems(REPAIR)).toEqual({});
  });

  it("marks the work on the trends", () => {
    expect(chartEvents({ maintenance: [REPAIR], now: day("2026-10-01") })).toEqual([
      expect.objectContaining({
        kind: "maintenance",
        t: day("2026-09-10"),
        until: day("2026-09-11"),
        title: "Repair",
      }),
    ]);
  });
});

describe("maintenance tab", () => {
  it("records work, which changes the normal state for an overhaul unless told otherwise", async () => {
    const { calls, user } = renderTab([]);
    await user.click(await screen.findByRole("button", { name: "Record maintenance" }));
    const dialog = within(screen.getByRole("dialog"));
    const changed = dialog.getByRole("checkbox", { name: /changed what is normal/ });
    expect(changed).not.toBeChecked();
    await user.selectOptions(dialog.getByLabelText("Work"), "overhaul");
    expect(changed).toBeChecked();

    await user.click(dialog.getByRole("button", { name: "Record" }));
    expect(dialog.getByText("Enter when the work began.")).toBeVisible();
    await user.type(dialog.getByLabelText("Started (required)"), "2026-09-10T08:00");
    await user.click(dialog.getByRole("button", { name: "Record" }));
    const sent = calls.find((c) => c.method === "POST")!;
    expect(sent.body).toMatchObject({
      kind: "overhaul",
      end_at: null,
      fault_from: null,
      new_baseline: true,
    });
  });

  it("links the case that recorded the work and removes an entry after a question", async () => {
    const { calls, user } = renderTab([REPAIR]);
    expect(await screen.findByRole("link", { name: "C-0004" })).toHaveAttribute("href", "/cases/4");
    await user.click(screen.getByRole("button", { name: /Repair of/ }));
    await user.click(await screen.findByRole("menuitem", { name: "Remove" }));
    expect(screen.getByRole("dialog")).toHaveAccessibleName(
      "Remove the maintenance record of 10 Sep 2026 08:00?",
    );
    await user.click(screen.getByRole("button", { name: "Remove" }));
    expect(calls.some((c) => c.method === "DELETE" && c.path === "/maintenance/1")).toBe(true);
    // The button that had the focus went with the row.
    await screen.findByText("No maintenance recorded.");
    await waitFor(() =>
      expect(screen.getByRole("region", { name: "Maintenance" })).toContainElement(
        document.activeElement as HTMLElement,
      ),
    );
  });

  it("gives the focus back to the row when it stays", async () => {
    const { user } = renderTab([REPAIR]);
    const menu = await screen.findByRole("button", { name: /Repair of/ });
    await user.click(menu);
    await user.click(await screen.findByRole("menuitem", { name: "Remove" }));
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(menu).toHaveFocus());
  });

  it("dates a record of years ago with its year", async () => {
    renderTab([{ ...REPAIR, start_at: "1999-01-05T08:00:00Z", fault_from: null }]);
    expect(await screen.findByRole("row", { name: /Repair/ })).toHaveTextContent(
      "5 Jan 1999 08:00",
    );
  });

  it("changes an entry from what was shown, so that a later change is not replaced", async () => {
    const { calls, user } = renderTab([REPAIR]);
    await user.click(await screen.findByRole("button", { name: /Repair of/ }));
    await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
    const dialog = within(screen.getByRole("dialog"));
    await user.type(dialog.getByLabelText(/^Description/), ", new seal");
    await user.click(dialog.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    const { kind, start_at, end_at, fault_from, description, new_baseline } = REPAIR;
    const sent = calls.find((c) => c.method === "PUT")!.body as Record<string, unknown>;
    expect(sent.description).toBe(`${description}, new seal`);
    expect(sent.seen).toEqual({ kind, start_at, end_at, fault_from, description, new_baseline });
  });

  it("only shows the work to who may not record it", async () => {
    renderTab([REPAIR], { ...ADMIN, permissions: {} });
    expect(await screen.findByText(/Bearing temperature rising/)).toBeVisible();
    expect(screen.queryByRole("button", { name: "Record maintenance" })).toBeNull();
    expect(screen.queryByRole("button", { name: /Repair of/ })).toBeNull();
  });
});
