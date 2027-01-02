import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { RouterProvider, createMemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import type { AssetType } from "../../api/registry";
import { fakeApi } from "../../test/fakeApi";
import { SaveAsTemplateButton } from "../models/SaveAsTemplate";
import { TemplateEditor } from "./TemplateEditor";
import { definitionFrom, formFrom, formProblems } from "./templateForm";

const PUMP: AssetType = {
  id: 1,
  code: "pump",
  name: "Centrifugal pump",
  description: "",
  iso_class: "PU",
  retired: false,
  roles: [
    { code: "motor_current", name: "Motor current", unit: "A", quantity: "current" },
    {
      code: "de_bearing_temp",
      name: "DE bearing temperature",
      unit: "°C",
      quantity: "temperature",
    },
    { code: "flow", name: "Flow", unit: "m³/h", quantity: "volume_flow" },
  ],
};
const ROLES = PUMP.roles.map((r) => r.code);
const DEFINITION = {
  algorithm: "aakr",
  params: { seed: 42 },
  sensors: [
    { role: "motor_current", required: true },
    { role: "de_bearing_temp", required: false },
    { role: "flow", required: false },
  ],
  training_periods: [{ start: "-170d", end: "-60d" }],
  validation_period: { start: "-60d", end: "-30d" },
  mode_filters: ["{motor_current} > 90"],
  alert_rules: {
    di: { warning: 20, alert: 35 },
    sensors: [{ role: "de_bearing_temp", warning: 3, alert: 5 }],
  },
};
const NAMES = { name: "standard", model_name: "main", description: "" };

const stored = (id: number, sent: unknown) => ({
  id,
  required_roles: ["motor_current"],
  optional_roles: ["de_bearing_temp", "flow"],
  updated_at: "2026-10-29T00:00:00Z",
  updated_by: 1,
  ...(sent as object),
});

function wrap(ui: React.ReactNode) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <RouterProvider router={createMemoryRouter([{ path: "/", element: ui }])} />
    </QueryClientProvider>,
  );
  return userEvent.setup();
}

describe("template form", () => {
  it("reads a definition and writes the same one back, keeping the algorithm settings", () => {
    const form = formFrom(PUMP, DEFINITION, NAMES);
    expect(form.use).toEqual({
      motor_current: "required",
      de_bearing_temp: "optional",
      flow: "optional",
    });
    expect(formProblems(form, ROLES)).toEqual([]);
    expect(definitionFrom(form, ROLES, DEFINITION)).toEqual(DEFINITION);
  });

  it("says what is wrong in words", () => {
    const form = formFrom(PUMP, DEFINITION, { ...NAMES, model_name: "has space" });
    form.training = [{ start: "30", end: "60" }];
    form.di = { warning: "40", alert: "35" };
    form.filters = "{speed} > 1";
    expect(formProblems(form, ROLES)).toEqual([
      "Model name: 1 to 64 letters, digits, '.', '_' or '-' (no spaces).",
      "Training period 1: the start is further back than the end.",
      "Deviation Index limits: the warning limit is above 0 and below the alert limit.",
      'Mode filter "{speed} > 1": the type has no role speed.',
    ]);
  });
});

describe("template editor", () => {
  it("makes a new template from the type's roles", async () => {
    const { calls } = fakeApi({
      "POST /model-templates": (c) => ({ status: 201, body: stored(3, c.body) }),
    });
    let closed = false;
    const user = wrap(
      <TemplateEditor type={PUMP} existing={["standard"]} onClose={() => (closed = true)} />,
    );
    await user.type(screen.getByLabelText("Template name"), "standard");
    await user.selectOptions(screen.getByLabelText("Use of Motor current"), "required");
    await user.selectOptions(screen.getByLabelText("Use of Flow"), "optional");
    await user.click(screen.getByRole("button", { name: "Save template" }));
    expect(
      screen.getByText("Use at least 3 roles: the model estimates each sensor from the others."),
    ).toBeInTheDocument();
    // What is missing stands at the button, out of the part that scrolls.
    const missing = screen.getByText(/^Use at least 3 roles/);
    expect(missing.closest(".dlgb")).toBeNull();
    await user.selectOptions(screen.getByLabelText("Use of DE bearing temperature"), "optional");
    await user.type(screen.getByLabelText("Training period 1 starts, days before"), "90");
    await user.type(screen.getByLabelText("Training period 1 ends, days before"), "30");
    await user.type(screen.getByLabelText("Validation period starts, days before"), "30");
    await user.type(screen.getByLabelText("Validation period ends, days before"), "10");
    await user.click(screen.getByRole("button", { name: "Save template" }));
    expect(
      screen.getByText('Centrifugal pump already has a template named "standard".'),
    ).toBeInTheDocument();
    expect(calls.some((c) => c.method === "POST")).toBe(false);

    const name = screen.getByLabelText("Template name");
    await user.clear(name);
    await user.type(name, "night duty");
    await user.click(screen.getByRole("button", { name: "Save template" }));
    await waitFor(() => expect(closed).toBe(true));
    const sent = calls.find((c) => c.method === "POST")!;
    expect(sent.body).toEqual({
      asset_type: "pump",
      name: "night duty",
      model_name: "main",
      description: "",
      definition: {
        sensors: [
          { role: "motor_current", required: true },
          { role: "de_bearing_temp", required: false },
          { role: "flow", required: false },
        ],
        training_periods: [{ start: "-90d", end: "-30d" }],
        validation_period: { start: "-30d", end: "-10d" },
        mode_filters: [],
        alert_rules: { di: { warning: 15, alert: 25 }, sensors: [] },
      },
    });
  });

  it("proposes a template from a model version and says what was left out", async () => {
    const { calls } = fakeApi({
      "GET /versions/9/template-draft": () => ({
        status: 200,
        body: {
          asset_type: "pump",
          model_name: "tuned",
          definition: DEFINITION,
          notes: ["P01.spare has no role on P-01; left out"],
        },
      }),
      "GET /asset-types": () => ({ status: 200, body: [PUMP] }),
      "GET /model-templates": () => ({ status: 200, body: [] }),
      "POST /model-templates": (c) => ({ status: 201, body: stored(4, c.body) }),
    });
    const user = wrap(<SaveAsTemplateButton versionId={9} />);
    await user.click(screen.getByRole("button", { name: "Save as template" }));
    const dialog = await screen.findByRole("dialog", {
      name: "New model template for Centrifugal pump",
    });
    expect(within(dialog).getByText("P01.spare has no role on P-01; left out")).toBeInTheDocument();
    expect(within(dialog).getByLabelText("Name of each model it creates")).toHaveValue("tuned");
    await user.type(within(dialog).getByLabelText("Template name"), "from P-01");
    await user.click(within(dialog).getByRole("button", { name: "Save template" }));
    await screen.findByRole("button", { name: "Save as template" });
    const sent = calls.find((c) => c.method === "POST")!;
    expect(sent.body).toMatchObject({
      name: "from P-01",
      model_name: "tuned",
      definition: DEFINITION,
    });
  });

  it("explains when a version cannot become a template", async () => {
    fakeApi({
      "GET /versions/9/template-draft": () => ({
        status: 400,
        body: {
          title: "P-01 has no equipment type; a template is made for a type",
          status: 400,
          code: "template_refused",
        },
      }),
    });
    const user = wrap(<SaveAsTemplateButton versionId={9} />);
    await user.click(screen.getByRole("button", { name: "Save as template" }));
    expect(
      await screen.findByText(/P-01 has no equipment type; a template is made for a type/),
    ).toBeInTheDocument();
  });
});
