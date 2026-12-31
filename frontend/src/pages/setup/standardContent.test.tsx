import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import type { ContentItem } from "../../api/standardContent";
import { fakeApi, sessionRoutes } from "../../test/fakeApi";
import { renderApp } from "../../test/renderApp";

const item = (code: string, state: ContentItem["state"], changes: string[] = []): ContentItem => ({
  kind: "failure_mode",
  asset_type: "centrifugal_pump",
  code,
  name: code[0]!.toUpperCase() + code.slice(1),
  state,
  changes,
});

describe("standard content", () => {
  it("takes over what is new at once, and asks before replacing the plant's own", async () => {
    let items = [
      item("cavitation", "new"),
      item("wear", "update", ["description: Old → New"]),
      item("misalignment", "changed", ["name: Ours → Standard"]),
      item("imbalance", "current"),
    ];
    const routes = sessionRoutes(true);
    routes["GET /standard-content"] = () => ({ status: 200, body: { release: "0.3.0", items } });
    routes["POST /standard-content"] = (c) => {
      const body = c.body as { decision: string; items: { code: string }[] };
      const chosen = body.items.map((i) => i.code);
      const state = body.decision === "take_over" ? "current" : "own";
      items = items.map((i) => (chosen.includes(i.code) ? { ...i, state, changes: [] } : i));
      return { status: 200, body: { release: "0.3.0", items } };
    };
    const { calls } = fakeApi(routes);
    renderApp("/setup/types?tab=standard");
    const user = userEvent.setup();

    expect(await screen.findByText("To decide, release 0.3.0 (3)")).toBeInTheDocument();
    expect(screen.getByText("description: Old → New")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Take over all new and updated \(2\)/ }));
    expect(await screen.findByText("To decide, release 0.3.0 (1)")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /^Take over Misalignment/ }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("name: Ours → Standard")).toBeInTheDocument();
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
