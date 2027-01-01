import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { RouterProvider, createMemoryRouter } from "react-router-dom";
import { expect, it } from "vitest";

import type { FailureMode } from "../../api/diagnostics";
import type { AssetType } from "../../api/registry";
import { NO_DETAILS } from "../../app/work";
import { fakeApi } from "../../test/fakeApi";
import { ModeForm } from "./ModeForm";

const TYPE = {
  code: "pump",
  name: "Pump",
  roles: [{ code: "flow", name: "Flow", unit: "m³/h", quantity: "flow" }],
} as unknown as AssetType;
const MODE: FailureMode = {
  asset_type: "centrifugal_pump",
  id: 4,
  code: "wear",
  name: "Wear",
  version: 1,
  iso_code: null,
  description: "",
  symptoms: [{ role: "flow", direction: "down", weight: 1, need: "usual" }],
  tasks: [{ ...NO_DETAILS, description: "Check the strainer", hours: 2 }],
  comment: "",
  updated_at: "2026-10-01T00:00:00Z",
  updated_by: null,
  retired_at: null,
};

it("keeps who does a task, the state of the equipment, the hours and the parts", async () => {
  const { calls } = fakeApi({
    "GET /reference/iso14224": () => ({
      status: 200,
      body: { failure_modes: [], equipment_classes: [] },
    }),
    "PUT /library": () => ({ status: 200, body: { ...MODE, version: 2 } }),
  });
  let done = false;
  const form = <ModeForm type={TYPE} mode={MODE} onDone={() => (done = true)} />;
  const router = createMemoryRouter([{ path: "/", element: form }]);
  render(
    <QueryClientProvider client={new QueryClient()}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  const user = userEvent.setup();
  await user.selectOptions(screen.getByLabelText("Who does task 1"), "Operator");
  await user.click(screen.getByRole("button", { name: "Add a task" }));
  await user.type(screen.getByLabelText("Parts for task 2"), "Wear rings");
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(screen.getByText("Task 2: say what is to be done")).toBeVisible();
  await user.type(screen.getByLabelText("Task 2"), "Replace the rings");
  await user.selectOptions(screen.getByLabelText("Equipment state for task 2"), "Stopped");
  await user.type(screen.getByLabelText("Hours of task 2"), "4,5");
  await user.click(screen.getByRole("button", { name: "Add a task" })); // left empty: not saved
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(done).toBe(true));
  expect(calls.find((c) => c.method === "PUT")!.body).toMatchObject({
    tasks: [
      { description: "Check the strainer", by: "Operator", needs: null, parts: null, hours: 2 },
      {
        description: "Replace the rings",
        by: null,
        needs: "Stopped",
        parts: "Wear rings",
        hours: 4.5,
      },
    ],
  });
});
