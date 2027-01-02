import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import type { ContentItem, ModeBody } from "../../api/standardContent";
import { fakeApi, sessionRoutes } from "../../test/fakeApi";
import { renderApp } from "../../test/renderApp";

const mode = (description: string, more: Partial<ModeBody> = {}): ModeBody => ({
  name: "Wear",
  iso_code: null,
  description,
  symptoms: [{ role: "discharge_pressure", direction: "down", weight: 1 }],
  tasks: [{ description: "Check the clearances" }],
  ...more,
});

const item = (
  code: string,
  state: ContentItem["state"],
  plant: ModeBody | null = mode("Ours"),
  standard = mode("Standard"),
): ContentItem => ({
  kind: "failure_mode",
  asset_type: "centrifugal_pump",
  code,
  name: code[0]!.toUpperCase() + code.slice(1),
  state,
  standard,
  plant,
});

describe("standard content", () => {
  it("takes over what is new at once, and asks before replacing the plant's own", async () => {
    let items = [
      item("cavitation", "new", null),
      item("wear", "update"),
      item(
        "misalignment",
        "changed",
        mode("Shafts out of line", {
          symptoms: [
            { role: "discharge_pressure", direction: "down", weight: 1 },
            { role: "motor_current", direction: "up", weight: 2, need: "key" },
          ],
        }),
        mode("Shafts out of line", {
          symptoms: [{ role: "discharge_pressure", direction: "down", weight: 1.5 }],
          tasks: [{ description: "Check the clearances", by: "Operator", hours: 2 }],
        }),
      ),
      item("imbalance", "current"),
    ];
    const routes = sessionRoutes(true);
    routes["GET /standard-content"] = () => ({ status: 200, body: { release: "0.3.0", items } });
    routes["POST /standard-content"] = (c) => {
      const body = c.body as { decision: string; items: { code: string }[] };
      const chosen = body.items.map((i) => i.code);
      const state = body.decision === "take_over" ? "current" : "own";
      items = items.map((i) => (chosen.includes(i.code) ? { ...i, state } : i));
      return { status: 200, body: { release: "0.3.0", items } };
    };
    const { calls } = fakeApi(routes);
    renderApp("/setup/types?tab=standard");
    const user = userEvent.setup();

    expect(await screen.findByText("To decide, release 0.3.0 (3)")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Take over all new and updated \(2\)/ }));
    expect(await screen.findByText("To decide, release 0.3.0 (1)")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /^Take over Misalignment/ }));
    const dialog = await screen.findByRole("dialog");
    // Both versions in the words of the library, and only what differs is marked.
    const rows = within(dialog)
      .getAllByRole("row")
      .map((r) =>
        within(r)
          .queryAllByRole("cell")
          .map((c) => c.textContent),
      )
      .filter((r) => r.length > 0);
    expect(rows).toEqual([
      ["Name", "Wear", "Wear", ""],
      ["ISO 14224", "None", "None", ""],
      ["Description", "Shafts out of line", "Shafts out of line", ""],
      ["Discharge pressure", "Fall, weight 1", "Fall, weight 1.5", "Changed"],
      ["Motor current", "Rise, weight 2, not judged if not measured", "—", "Removed"],
      ["Check the clearances", "No details", "Operator, 2 h", "Changed"],
    ]);
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await user.click(screen.getByRole("button", { name: /^Keep our version of Misalignment/ }));
    expect(await screen.findByText("Nothing to decide.")).toBeInTheDocument();
    expect(screen.getByText("Your version kept")).toBeInTheDocument();

    const sent = calls.filter((c) => c.method === "POST" && c.path === "/standard-content");
    await waitFor(() => expect(sent).toHaveLength(2));
    expect(sent.map((c) => (c.body as { decision: string }).decision)).toEqual([
      "take_over",
      "keep_own",
    ]);
  });
});
