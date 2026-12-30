import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import type { EquipmentPack } from "../../api/packs";
import { fakeApi } from "../../test/fakeApi";
import { ImportPackDialog } from "./Packs";

const PACK: EquipmentPack = {
  kind: "pmp.equipment-pack",
  format: 1,
  exported_at: null,
  asset_type: { code: "pump_b", name: "Pump B" },
  roles: [{ code: "flow", name: "Flow", unit: "m³/h" }],
  templates: [],
  failure_modes: [],
  dq_rules: [],
};

function wrap(ui: React.ReactNode) {
  render(<QueryClientProvider client={new QueryClient()}>{ui}</QueryClientProvider>);
  return userEvent.setup();
}

const file = (body: string) => new File([body], "pump_b.pack.json", { type: "application/json" });

describe("equipment pack import", () => {
  it("checks the pack, shows each change, then imports it", async () => {
    const { calls } = fakeApi({
      "POST /equipment-packs": (c) => {
        const preview = c.query.get("preview") === "true";
        return {
          status: 200,
          body: {
            asset_type: "pump_b",
            preview,
            imported: !preview,
            items: [
              { section: "type", item: "pump_b", action: "created", problem: null },
              { section: "role", item: "flow", action: "unchanged", problem: null },
              {
                section: "dq_rule",
                item: "flow",
                action: "updated",
                problem: null,
                changes: ["spike_pct: 30 → 40"],
                reaches: "3 tags mapped to flow on 2 equipment of this type",
              },
            ],
          },
        };
      },
    });
    let imported = "";
    const user = wrap(<ImportPackDialog onClose={() => {}} onImported={(t) => (imported = t)} />);
    await user.upload(screen.getByLabelText("Pack file (.json)"), file(JSON.stringify(PACK)));
    expect(await screen.findByText("Importing makes 2 changes for pump_b.")).toBeInTheDocument();
    expect(screen.getByText("New")).toBeInTheDocument();
    expect(screen.getByText("spike_pct: 30 → 40")).toBeInTheDocument();
    expect(
      screen.getByText("Reaches 3 tags mapped to flow on 2 equipment of this type."),
    ).toBeInTheDocument();
    expect(calls).toHaveLength(1);
    await user.click(screen.getByRole("button", { name: "Import" }));
    await waitFor(() => expect(imported).toBe("pump_b"));
    expect(calls.map((c) => c.query.get("preview"))).toEqual(["true", "false"]);
    expect(calls[1]!.body).toEqual(PACK);
  });

  it("will not import a pack with a refused item, and says why", async () => {
    fakeApi({
      "POST /equipment-packs": () => ({
        status: 200,
        body: {
          asset_type: "pump_b",
          preview: true,
          imported: false,
          items: [
            {
              section: "template",
              item: "standard",
              action: "refused",
              problem: "The asset type has no role 'rod_drop'",
            },
          ],
        },
      }),
    });
    const user = wrap(<ImportPackDialog onClose={() => {}} />);
    await user.upload(screen.getByLabelText("Pack file (.json)"), file(JSON.stringify(PACK)));
    expect(await screen.findByText("The asset type has no role 'rod_drop'")).toBeInTheDocument();
    expect(screen.getByText(/1 item is refused, so nothing can be imported/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Import" })).toBeDisabled();
  });

  it("refuses a file that is not JSON", async () => {
    const { calls } = fakeApi({});
    const user = wrap(<ImportPackDialog onClose={() => {}} />);
    await user.upload(screen.getByLabelText("Pack file (.json)"), file("not json"));
    expect(screen.getByText("pump_b.pack.json is not a pack file (JSON).")).toBeInTheDocument();
    expect(calls).toHaveLength(0);
  });
});
