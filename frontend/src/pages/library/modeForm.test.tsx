import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { RouterProvider, createMemoryRouter } from "react-router-dom";
import { expect, it } from "vitest";

import type { FailureMode, FailureModeIn } from "../../api/diagnostics";
import type { AssetType } from "../../api/registry";
import { NO_DETAILS } from "../../app/work";
import { fakeApi } from "../../test/fakeApi";
import { ModeForm } from "./ModeForm";

const role = (code: string, name: string, quantity = "ratio") => ({
  code,
  name,
  unit: "%",
  quantity,
});
const PUMP: AssetType = {
  id: 1,
  code: "pump",
  name: "Pump",
  description: "",
  iso_class: "PU",
  retired: false,
  roles: [
    role("phase", "Vibration phase", "angle"),
    role("vibration", "Vibration"),
    role("vibration_1x", "Vibration 1x"),
    role("bearing_temp", "Bearing temperature"),
  ],
};
const MODE: FailureMode = {
  id: 3,
  asset_type: "pump",
  code: "imbalance",
  version: 1,
  name: "Imbalance",
  iso_code: "VIB",
  description: "",
  symptoms: [
    { role: "vibration", direction: "up", weight: 1, need: "usual" },
    { role: "vibration_1x", direction: "up", weight: 3, need: "key" },
  ],
  tasks: [{ ...NO_DETAILS, description: "Balance the rotor" }],
  comment: "",
  updated_at: "2026-10-21T08:00:00Z",
  updated_by: null,
  retired_at: null,
};

it("keeps what a missing sensor means, and offers no angle as a symptom", async () => {
  const { calls } = fakeApi({
    "GET /reference/iso14224": () => ({
      status: 200,
      body: { failure_modes: [], equipment_classes: [] },
    }),
    "PUT /library": (c) => ({ status: 200, body: { ...MODE, ...(c.body as object), version: 2 } }),
  });
  const form = <ModeForm type={PUMP} mode={MODE} onDone={() => undefined} />;
  const router = createMemoryRouter([{ path: "/", element: form }]);
  render(
    <QueryClientProvider client={new QueryClient()}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  const user = userEvent.setup();
  const first = within(screen.getByLabelText("Role 1"));
  expect(first.queryByRole("option", { name: "Vibration phase" })).toBeNull();
  expect(screen.getByLabelText("If symptom 2 is not measured")).toHaveValue("key");

  await user.click(screen.getByRole("button", { name: "Add a symptom" }));
  await user.selectOptions(screen.getByLabelText("If symptom 3 is not measured"), "Left out");
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
  const sent = calls.find((c) => c.method === "PUT")!.body as FailureModeIn;
  expect(sent.symptoms).toEqual([
    ...MODE.symptoms,
    { role: "bearing_temp", direction: "up", weight: 1, need: "extra" },
  ]);
});
