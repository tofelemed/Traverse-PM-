import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import type { Asset } from "../../api/assets";
import { tagOf } from "../../test/answers";
import { asRole, ASSETS, type Call, fakeApi, sessionRoutes, unitRoutes } from "../../test/fakeApi";
import { TREE as SCOPE_TREE } from "../../test/fakeApi";
import { renderApp } from "../../test/renderApp";
import { canEditRegistry } from "./registryModel";

const assets = ASSETS as Asset[];
const SITE = { ...assets[0]!, id: 3, code: "SITE-A", name: "Site A", level: "site", parent_id: 1 };
const TREE = [...assets, SITE];

const pick = (sent: unknown, ...fields: string[]) =>
  Object.fromEntries(Object.entries(sent as object).filter(([key]) => fields.includes(key)));

describe("registry rules", () => {
  it("lets Model Engineers and Administrators change the registry", () => {
    const as = asRole;
    expect(canEditRegistry(as("administrator"))).toBe(true);
    expect(canEditRegistry(as("model_engineer"))).toBe(true);
    expect(canEditRegistry(as("analyst"))).toBe(false);
  });
});

function registryRoutes() {
  const routes = sessionRoutes(true);
  routes["GET /assets"] = (call) =>
    call.query.get("tree") === "true"
      ? { status: 200, body: SCOPE_TREE }
      : { status: 200, body: { items: TREE, next_cursor: null } };
  routes["GET /asset-types"] = () => ({
    status: 200,
    body: [
      {
        id: 1,
        code: "centrifugal_pump",
        name: "Centrifugal pump",
        description: "",
        iso_class: "PU",
        retired: false,
        roles: [{ code: "flow", name: "Flow", unit: "m³/h", quantity: "volume_flow" }],
      },
    ],
  });
  return routes;
}

describe("SCR-13 registry and import", () => {
  it("moves an asset and changes its criticality", async () => {
    const routes = registryRoutes();
    routes["PATCH /assets/7"] = (call) => ({
      status: 200,
      body: { ...TREE.find((a) => a.id === 7), ...pick(call.body, "criticality", "asset_type") },
    });
    const { calls } = fakeApi(routes);
    const user = userEvent.setup();
    renderApp("/setup/hierarchy?node=7");

    await user.selectOptions(await screen.findByLabelText("Criticality"), "A");
    await user.selectOptions(screen.getByLabelText("Equipment type"), "centrifugal_pump");
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH")).toBe(true));
    const patch = calls.find((c: Call) => c.method === "PATCH")!;
    // Not what was left as it was: someone else may have changed that meanwhile.
    expect(patch.body).toEqual({
      criticality: "A",
      criticality_basis: null,
      criticality_reason: null,
      asset_type: "centrifugal_pump",
    });
  });

  it("imports only after a clean validation, listing problems by sheet, line and column", async () => {
    const routes = registryRoutes();
    let attempt = 0;
    routes["POST /tags/import"] = (call) => {
      attempt += 1;
      const dryRun = call.query.get("dry_run") === "true";
      if (attempt === 1)
        return {
          status: 200,
          body: {
            committed: false,
            dry_run: true,
            counts: {},
            problems: [{ sheet: "tags", line: 4, column: "unit", message: "unit is required" }],
            changes: [],
          },
        };
      return {
        status: 200,
        body: {
          committed: !dryRun,
          dry_run: dryRun,
          counts: { assets: { created: 1, updated: 1, unchanged: 2 } },
          problems: [],
          changes: [
            {
              sheet: "assets",
              line: 3,
              item: "P-101",
              column: "description",
              before: "Feed pump",
              after: "",
            },
          ],
        },
      };
    };
    const { calls } = fakeApi(routes);
    const user = userEvent.setup();
    renderApp("/setup/hierarchy?import=1");

    const input = await screen.findByLabelText("Files");
    await user.upload(input, new File(["code,name\n"], "tags.csv", { type: "text/csv" }));
    const importButton = screen.getByRole("button", { name: "Import" });
    expect(importButton).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Validate" }));
    const report = await screen.findByRole("table", { name: "Validation report" });
    expect(within(report).getByText("unit is required")).toBeInTheDocument();
    expect(importButton).toBeDisabled();

    await user.click(screen.getByRole("button", { name: "Validate" }));
    expect(
      await screen.findByRole("table", { name: "Changes the import will make" }),
    ).toHaveTextContent("1 created, 1 updated, 2 unchanged");
    const fields = screen.getByRole("table", {
      name: "Fields the import will change on existing records",
    });
    expect(within(fields).getByText("Feed pump")).toBeInTheDocument();
    expect(within(fields).getByText("(blank)")).toBeInTheDocument();
    await user.click(importButton);
    expect(await screen.findByText("Imported.")).toBeInTheDocument();
    const sent = calls.filter((c) => c.path === "/tags/import");
    expect(sent.map((c) => c.query.get("dry_run"))).toEqual(["true", "true", "false"]);
    expect((sent[0]!.body as FormData).get("files")).toBeInstanceOf(File);
  });

  it("registers an unmapped tag with the gateway's name", async () => {
    const routes = { ...registryRoutes(), ...unitRoutes };
    routes["GET /unmapped-tags"] = () => ({
      status: 200,
      body: {
        items: [
          {
            source: "gw-1",
            source_name: "K101.NEW.PV",
            first_seen: "2026-10-20T00:00:00Z",
            last_seen: "2026-10-21T00:00:00Z",
            count: 1440,
          },
        ],
        next_cursor: null,
      },
    });
    routes["POST /unmapped-tags/promote"] = (call) => ({
      status: 201,
      body: tagOf(99, call.body),
    });
    const { calls } = fakeApi(routes);
    const user = userEvent.setup();
    renderApp("/setup/tags");

    await user.click(await screen.findByRole("button", { name: "Register and map" }));
    const dialog = await screen.findByRole("dialog", { name: "Register and map a tag" });
    const register = within(dialog).getByRole("button", { name: "Register tag" });
    await user.click(register); // nothing chosen yet: says what is missing, sends nothing
    expect(within(dialog).getByText("Choose the equipment.")).toBeTruthy();
    expect(calls.some((c) => c.path === "/unmapped-tags/promote")).toBe(false);
    await user.selectOptions(within(dialog).getByLabelText("Equipment"), "K-101");
    await within(dialog).findByRole("option", { name: /°C/ });
    await user.selectOptions(within(dialog).getByLabelText("Unit"), "°C");
    await user.click(register);
    await waitFor(() =>
      expect(calls.find((c) => c.path === "/unmapped-tags/promote")?.body).toMatchObject({
        source: "gw-1",
        source_name: "K101.NEW.PV",
        asset: "K-101",
        unit: "°C",
      }),
    );
  });

  it("shows the registry without change controls to other roles", async () => {
    const routes = registryRoutes();
    routes["GET /auth/me"] = () => ({
      status: 200,
      body: {
        user: asRole("viewer"),
        csrf_token: "c",
      },
    });
    fakeApi(routes);
    renderApp("/setup/hierarchy");
    expect(await screen.findByText(/administrators change the register/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Edit/ })).not.toBeInTheDocument();
  });

  it("offers a template only to who may apply it", async () => {
    const template = {
      id: 4,
      asset_type: "centrifugal_pump",
      name: "standard",
      model_name: "main",
      description: "",
      definition: {},
      required_roles: [],
      optional_roles: [],
      updated_at: "2026-10-20T00:00:00Z",
      updated_by: null,
    };
    for (const [role, shown] of [
      ["operator", 0],
      ["model_engineer", 1],
    ] as const) {
      const routes = registryRoutes();
      routes["GET /auth/me"] = () => ({
        status: 200,
        body: { user: asRole(role), csrf_token: "c" },
      });
      routes["GET /model-templates"] = () => ({ status: 200, body: [template] });
      fakeApi(routes);
      const { unmount } = renderApp("/setup/types");
      expect(await screen.findByText("standard")).toBeVisible();
      expect(screen.queryAllByRole("link", { name: "Apply a template" })).toHaveLength(shown);
      unmount();
    }
  });
});
