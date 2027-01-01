import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import type { Asset } from "../../api/assets";
import { Criticality } from "../../components/Criticality";
import { ASSETS, TREE, fakeApi, sessionRoutes } from "../../test/fakeApi";
import { renderApp } from "../../test/renderApp";

const PUMP = { ...(ASSETS as Asset[]).find((a) => a.id === 7)!, criticality: "C" };

function open() {
  const routes = sessionRoutes(true);
  routes["GET /assets"] = (c) =>
    c.query.get("tree") === "true"
      ? { status: 200, body: TREE }
      : { status: 200, body: { items: [PUMP], next_cursor: null } };
  routes["GET /criticality/proposal"] = (c) => ({
    status: 200,
    body: { criticality: c.query.get("production") === "High" ? "A" : "C" },
  });
  routes["PATCH /assets/7"] = () => ({ status: 200, body: PUMP });
  const { calls } = fakeApi(routes);
  renderApp("/setup/hierarchy?node=7");
  return { calls, user: userEvent.setup() };
}

describe("the criticality of equipment", () => {
  it("follows from the consequences, and another class asks for a reason", async () => {
    const { calls, user } = open();
    const production = await screen.findByLabelText("Production");
    const own = () => screen.getByLabelText<HTMLSelectElement>("Criticality");
    const save = () => screen.getByRole<HTMLButtonElement>("button", { name: "Save changes" });
    expect(own().value).toBe("C");
    await user.selectOptions(production, "High");
    await waitFor(() => expect(own().value).toBe("A"));
    expect(screen.queryByLabelText(/^Reason for/)).toBeNull();

    await user.selectOptions(own(), "B");
    expect(save().disabled).toBe(true);
    await user.click(screen.getByLabelText("Reason for B instead of A"));
    await user.paste("Summer only");
    await user.selectOptions(screen.getByLabelText("Spare installed"), "no");
    await waitFor(() => expect(save().disabled).toBe(false));
    expect(own().value).toBe("B"); // a further answer does not undo the decision
    await user.click(save());
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH")).toBe(true));
    expect(calls.find((c) => c.method === "PATCH")!.body).toMatchObject({
      criticality: "B",
      criticality_basis: {
        safety: null,
        environment: null,
        production: "High",
        repair_cost: null,
        spare_installed: false,
      },
      criticality_reason: "Summer only",
    });
  });

  it("keeps a class without a reason as it is", async () => {
    const { calls, user } = open();
    await screen.findByLabelText("Production");
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH")).toBe(true));
    expect(calls.find((c) => c.method === "PATCH")!.body).toMatchObject({
      criticality: "C",
      criticality_basis: null,
      criticality_reason: null,
    });
  });
});

describe("the class badge", () => {
  const basis = {
    safety: "Low",
    environment: null,
    production: "High",
    repair_cost: null,
    spare_installed: false,
    proposed: "A",
    reason: "Summer only",
  } as const;

  it("tells the reason on focus, and Escape closes it", async () => {
    render(<Criticality of={{ criticality: "B", criticality_basis: basis }} />);
    const user = userEvent.setup();
    const text = "Safety low, production high, no spare installed. Chosen over A: Summer only";
    await user.tab();
    const badge = screen.getByRole("button", { name: "Criticality B", description: text });
    expect((await screen.findByRole("tooltip")).textContent).toBe(text);
    expect(document.activeElement).toBe(badge);
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("tooltip")).toBeNull());
  });

  it("is plain text without one", () => {
    render(<Criticality of={{ criticality: "B", criticality_basis: null }} />);
    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.getByText("B")).toBeTruthy();
  });
});
