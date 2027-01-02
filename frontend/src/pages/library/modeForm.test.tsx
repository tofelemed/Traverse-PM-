import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { RouterProvider, createMemoryRouter } from "react-router-dom";
import { expect, it } from "vitest";

import type { FailureMode, FailureModeIn } from "../../api/diagnostics";
import type { AssetType } from "../../api/registry";
import { NO_DETAILS } from "../../app/work";
import { type Call, type Handler, fakeApi } from "../../test/fakeApi";
import { ModeForm } from "./ModeForm";
import { ModeVersionDialog } from "./ModeVersion";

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

const saved = (c: Call) => {
  const { asset_type, code, name, symptoms, tasks } = c.body as FailureModeIn;
  return { ...MODE, asset_type, code, name, symptoms, tasks, version: 3 };
};

function open(element: React.ReactNode, routes: Record<string, Handler> = {}) {
  const { calls } = fakeApi({
    "GET /reference/iso14224": () => ({
      status: 200,
      body: { failure_modes: [], equipment_classes: [] },
    }),
    "PUT /library": (c) => ({ status: 200, body: saved(c) }),
    ...routes,
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <RouterProvider router={createMemoryRouter([{ path: "/", element }])} />
    </QueryClientProvider>,
  );
  return { calls, user: userEvent.setup() };
}

it("keeps what a missing sensor means, and offers no angle as a symptom", async () => {
  const { calls, user } = open(<ModeForm type={PUMP} mode={MODE} onDone={() => undefined} />);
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

it("adds a mode under a name of its own: one that exists is refused, not replaced", async () => {
  const taken = "Centrifugal pump already has a failure mode named Imbalance (retired).";
  const { calls, user } = open(<ModeForm type={PUMP} mode={null} onDone={() => undefined} />, {
    "POST /library": () => ({
      status: 409,
      body: { code: "exists", title: "Failure mode not saved", status: 409, detail: taken },
    }),
  });
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(screen.getAllByText(/The name/).map((e) => e.textContent)).toEqual([
    "The name is required",
  ]);
  await user.type(screen.getByLabelText("Name"), "Imbalance");
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(await screen.findByText(taken)).toBeVisible();
  expect(calls.filter((c) => c.path === "/library").map((c) => c.method)).toEqual(["POST"]);
  // The refusal is of the earlier entry.
  await user.type(screen.getByLabelText("Name"), " of the rotor");
  expect(screen.queryByText(taken)).toBeNull();
});

it("says once that someone else changed the mode, and replaces it when saved again", async () => {
  const changed =
    "The failure mode was changed meanwhile, to: version 2. Save again to replace it.";
  let done = false;
  const { calls, user } = open(<ModeForm type={PUMP} mode={MODE} onDone={() => (done = true)} />, {
    "PUT /library": (c) =>
      (c.body as { seen?: number }).seen === undefined
        ? { status: 200, body: saved(c) }
        : {
            status: 409,
            body: { code: "changed_meanwhile", title: "Changed", status: 409, detail: changed },
          },
  });
  await user.type(screen.getByLabelText("Description"), "Rotor");
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(await screen.findByText(changed)).toBeVisible();
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(done).toBe(true));
  const puts = calls.filter((c) => c.method === "PUT").map((c) => c.body as { seen?: number });
  expect(puts.map((b) => b.seen)).toEqual([1, undefined]);
});

it("shows an earlier version, and makes it the next one when it is restored", async () => {
  const { calls, user } = open(
    <ModeVersionDialog
      version={MODE}
      current={{ ...MODE, version: 2, symptoms: MODE.symptoms.slice(0, 1) }}
      may
      roleName={(code) => PUMP.roles.find((r) => r.code === code)!.name}
      onClose={() => undefined}
    />,
  );
  const dialog = screen.getByRole("dialog", { name: "Imbalance, version 1" });
  expect(within(dialog).getByText("Balance the rotor")).toBeVisible();
  await user.click(within(dialog).getByRole("button", { name: "Restore this version" }));
  await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
  expect(calls.find((c) => c.method === "PUT")!.body).toMatchObject({
    code: MODE.code,
    symptoms: MODE.symptoms,
    comment: "Version 1 restored",
    seen: 2,
  });
});
