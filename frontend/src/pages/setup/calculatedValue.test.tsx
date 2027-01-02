import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type { CalculatedSetup } from "../../api/calculated";
import type { Tag } from "../../api/types";
import { FORMULAS, choicesOf, efficiencyOf, previewOf, pumpTags } from "../../test/calculatedFake";
import { asRole, fakeApi, sessionRoutes } from "../../test/fakeApi";
import { renderApp } from "../../test/renderApp";
import { asked, blank, pastText, read, saved, wrongUnit } from "./calculatedModel";

const [HEAD, EFFICIENCY, DEVIATION] = FORMULAS;
const PUMP = { id: 7, code: "P-104A" };
const TAGS = pumpTags(PUMP.code);

describe("the form of a calculated value", () => {
  it("finds each input by its role, in the order of preference", () => {
    expect(blank(HEAD!, TAGS, PUMP.code).inputs).toEqual({
      suction_pressure: 42,
      discharge_pressure: 43,
      running: 44, // motor power before flow
      density: 0,
    });
  });

  it("takes no tag in a unit the formula cannot use, and names it", () => {
    const inMbar = TAGS.map((t) => (t.id === 42 ? { ...t, unit: "mmH₂O" } : t));
    expect(blank(HEAD!, inMbar, PUMP.code).inputs.suction_pressure).toBe(0);
    expect(wrongUnit(HEAD!.inputs[0]!, inMbar, PUMP.code)?.source_name).toBe("P-104A.PI1");
    expect(wrongUnit(HEAD!.inputs[0]!, TAGS, PUMP.code)).toBeUndefined();
  });

  it("asks for a constant only where it is needed", () => {
    const density = EFFICIENCY!.constants.find((c) => c.key === "density")!;
    const inMass = TAGS.map((t) => (t.id === 41 ? { ...t, unit: "t/h" } : t));
    expect(asked(density, { flow: 41 }, TAGS)).toBe(false);
    expect(asked(density, { flow: 41 }, inMass)).toBe(true);
    expect(asked(density, { flow: 41, density: 46 }, inMass)).toBe(false); // it is measured
    const speed = DEVIATION!.constants.find((c) => c.key === "design_speed")!;
    expect(asked(speed, { flow: 41 }, TAGS)).toBe(false);
    expect(asked(speed, { flow: 41, speed: 47 }, TAGS)).toBe(true);
  });

  it("reads a curve, without its empty rows", () => {
    const typed = blank(DEVIATION!, TAGS, PUMP.code);
    typed.inputs.head = 48;
    typed.texts.running_above = "10";
    typed.curves.curve = [
      ["0", "120"],
      ["", ""],
      ["100", "90.5"],
    ];
    const problems: string[] = [];
    expect(read(DEVIATION!, typed, TAGS, problems)).toEqual({
      inputs: { head: 48, flow: 41 },
      constants: {
        curve: [
          [0, 120],
          [100, 90.5],
        ],
        running_above: 10,
      },
    });
    expect(problems).toEqual([]);

    typed.curves.curve = [
      ["0", "120"],
      ["100", ""],
    ];
    read(DEVIATION!, typed, TAGS, problems);
    expect(problems).toHaveLength(1);
  });

  it("opens with what was saved", () => {
    const value = efficiencyOf(PUMP);
    const typed = saved(EFFICIENCY!, value);
    expect(read(EFFICIENCY!, typed, TAGS, [])).toEqual({
      inputs: { flow: 41, suction_pressure: 42, discharge_pressure: 43, power: 44 },
      constants: value.constants,
    });
  });

  it("says how far the past is calculated", () => {
    expect(pastText(null)).toBeNull();
    expect(pastText({ status: "running", percent: 40.4, error: null })).toContain("40 %");
    expect(pastText({ status: "failed", percent: 40, error: "x" })).toContain("failed");
  });
});

function routes(tags: Tag[] = [], value = efficiencyOf(PUMP)) {
  return {
    ...sessionRoutes(true),
    "GET /tags": () => ({ status: 200, body: { items: tags, next_cursor: null } }),
    "GET /calculated-values": () => ({ status: 200, body: tags.length ? [value] : [] }),
    "GET /calculated-values/choices": () => ({ status: 200, body: choicesOf(PUMP.code) }),
    "POST /calculated-values/preview": () => ({
      status: 200,
      body: previewOf(Date.parse("2026-10-21T08:00:00Z")),
    }),
    "POST /calculated-values": () => ({ status: 201, body: value }),
    "PUT /calculated-values/90": () => ({ status: 200, body: value }),
    "DELETE /calculated-values/90": () => ({ status: 204 }),
  };
}

describe("add a calculated value", () => {
  it("shows the last days before it can be saved, and again after a change", async () => {
    const { calls } = fakeApi(routes());
    const user = userEvent.setup();
    const { router } = renderApp("/setup/tags/calculated?asset=7");
    await user.selectOptions(await screen.findByLabelText("Calculate"), "pump_efficiency");
    expect(screen.getByLabelText("Tag for flow")).toHaveProperty("value", "41");
    const look = () => screen.getByRole("button", { name: "Calculate the last 7 days" });

    await user.click(look()); // constants missing: says so and asks nothing
    expect(screen.getByText(/motor efficiency/)).toBeTruthy();
    expect(calls.some((c) => c.path.endsWith("/preview"))).toBe(false);

    await user.type(screen.getByLabelText("Motor efficiency (%)"), "94");
    await user.type(screen.getByLabelText("Calculate while flow is above (m³/h)"), "10");
    expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
    await user.click(look());
    await screen.findByRole("button", { name: "Save" });
    expect(screen.getByText("1,440 (14 %)")).toBeTruthy(); // the day it stood still

    // Another constant: what is on screen no longer belongs to it.
    await user.clear(screen.getByLabelText("Motor efficiency (%)"));
    await user.type(screen.getByLabelText("Motor efficiency (%)"), "95");
    expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
    await user.click(look());
    await user.click(await screen.findByRole("button", { name: "Save" }));

    await waitFor(() => expect(router.state.location.pathname).toBe("/setup/tags"));
    const sent = calls.find((c) => c.method === "POST" && c.path === "/calculated-values")!;
    const setup: CalculatedSetup = {
      asset: "P-104A",
      formula: "pump_efficiency",
      inputs: { flow: 41, suction_pressure: 42, discharge_pressure: 43, power: 44 },
      constants: { motor_efficiency: 95, running_above: 10 },
    };
    expect(sent.body).toEqual({
      ...setup,
      name: "P-104A.PUMP_EFFICIENCY",
      description: "Pump efficiency",
      range_lo: 0,
      range_hi: 100,
    });
  });

  it("names the models a change asks to retrain", async () => {
    const value = efficiencyOf(PUMP, { models: ["P-104A / main"] });
    const { calls } = fakeApi(routes([value.tag], value));
    const user = userEvent.setup();
    const { client } = renderApp("/setup/tags/calculated?asset=7&tag=90");
    const refreshed = vi.spyOn(client, "invalidateQueries");
    const constant = await screen.findByLabelText("Motor efficiency (%)");
    expect(constant).toHaveProperty("value", "94");
    expect(screen.getByLabelText("Calculate")).toHaveProperty("disabled", true);
    await user.clear(constant);
    await user.type(constant, "92");
    await user.click(screen.getByRole("button", { name: "Calculate the last 7 days" }));
    const save = await screen.findByRole("button", { name: "Save and calculate again" });
    expect(screen.getByText(/P-104A \/ main/)).toBeTruthy();
    await user.click(save);
    await waitFor(() =>
      expect(calls.find((c) => c.method === "PUT")?.body).toMatchObject({
        constants: { motor_efficiency: 92, running_above: 10 },
        seen: 1, // the revision the change began from
      }),
    );
    await waitFor(() => expect(refreshed).toHaveBeenCalledWith({ queryKey: ["model-reviews"] }));
  });

  it("asks before what was typed is left", async () => {
    const value = efficiencyOf(PUMP);
    fakeApi(routes([value.tag], value));
    const user = userEvent.setup();
    const { router } = renderApp("/setup/tags/calculated?asset=7&tag=90");
    await user.type(await screen.findByLabelText("Motor efficiency (%)"), ".5");
    void router.navigate("/setup/tags");
    const dialog = await screen.findByRole("dialog", { name: "Leave without saving?" });
    expect(router.state.location.pathname).toBe("/setup/tags/calculated");
    await user.click(within(dialog).getByRole("button", { name: "Leave" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/setup/tags"));
  });

  it("is closed to a role that cannot change tags", async () => {
    const { calls } = fakeApi({
      ...routes(),
      "GET /auth/me": () => ({
        status: 200,
        body: { user: asRole("viewer"), csrf_token: "c", version: "1" },
      }),
    });
    renderApp("/setup/tags/calculated?asset=7");
    await screen.findByRole("main");
    await waitFor(() => expect(screen.queryByLabelText("Calculate")).toBeNull());
    expect(calls.some((c) => c.path.startsWith("/calculated-values"))).toBe(false);
  });
});

describe("a calculated value among the tags", () => {
  const value = efficiencyOf(PUMP, { past: { status: "running", percent: 40, error: null } });

  it("says what it is made of and how far it is, and is removed as one", async () => {
    const { calls } = fakeApi(routes([value.tag], value));
    const user = userEvent.setup();
    renderApp("/setup/tags?asset=7");
    expect(await screen.findByText(/P-104A\.FI, P-104A\.PI1/)).toBeTruthy();
    expect(screen.getByText("Calculating the past, 40 %")).toBeTruthy();

    await user.click(screen.getByRole("button", { name: /Actions for P-104A\.PUMP_EFFICIENCY/ }));
    await user.click(await screen.findByRole("menuitem", { name: "Remove" }));
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Remove" }));
    await waitFor(() =>
      expect(calls.find((c) => c.method === "DELETE")?.path).toBe("/calculated-values/90"),
    );
  });
});
