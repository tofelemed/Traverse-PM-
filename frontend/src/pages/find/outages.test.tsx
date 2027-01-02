import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import type { Outage } from "../../api/outages";
import { extensionProblem, outageLine, outageProblems } from "../../app/outages";
import { assetPage } from "../../test/answers";
import { ASSETS, MODELS, asRole, fakeApi, sessionRoutes } from "../../test/fakeApi";
import { renderApp } from "../../test/renderApp";
import { type BuilderDraft, leftOutOf, timeLeft } from "../models/builderModel";

const HOUR = 3_600_000;
const DAY = 24 * HOUR;
const inDays = (days: number) => new Date(Date.now() + days * DAY).toISOString();

const OUTAGE: Outage = {
  id: 3,
  asset_id: 5,
  asset_code: "SA-AMM",
  asset_name: "Ammonia unit",
  start_at: inDays(-1),
  end_at: inDays(4),
  reason: "Turnaround",
  planned_by: "olga",
  can_change: true,
};
const COMING: Outage = {
  ...OUTAGE,
  id: 4,
  asset_id: 7,
  asset_code: "P-104A",
  asset_name: "BFW pump P-104A",
  start_at: inDays(10),
  end_at: inDays(12),
  reason: "Seal replacement",
};

function open(
  path: string,
  outages: Outage[],
  role = "operator",
  routes: Parameters<typeof fakeApi>[0] = {},
) {
  const api = fakeApi({
    ...sessionRoutes(true),
    "GET /auth/me": () => ({ status: 200, body: { user: asRole(role), csrf_token: "c" } }),
    "GET /outages": () => ({ status: 200, body: outages }),
    "POST /assets/5/outages": () => ({ status: 201, body: OUTAGE }),
    "PATCH /outages/3": () => ({ status: 200, body: OUTAGE }),
    "POST /outages/3/end": () => ({ status: 200, body: OUTAGE }),
    "DELETE /outages/4": () => ({ status: 204 }),
    ...routes,
  });
  renderApp(path);
  return { ...api, user: userEvent.setup() };
}

describe("the outage a page names", () => {
  const now = Date.parse("2026-10-05T12:00:00Z");
  const on = (from: string, to: string, reason: string): Outage => ({
    ...OUTAGE,
    start_at: `2026-10-${from}:00:00Z`,
    end_at: `2026-10-${to}:00:00Z`,
    reason,
  });

  it("lasts to the end of the last one that follows without a gap", () => {
    const unit = on("04T06", "06T06", "Turnaround");
    const machine = on("05T06", "08T06", "Bearing");
    const after = on("08T06", "09T06", "Test run");
    const later = on("20T06", "21T06", "Inspection");
    expect(outageLine([unit, later], now)).toEqual({
      current: true,
      text: "Planned outage until 06 Oct 06:00",
    });
    expect(outageLine([unit, machine, after, later], now)!.text).toBe(
      "Planned outage until 09 Oct 06:00",
    );
  });

  it("is the next one while none is under way, and none once all are over", () => {
    const next = on("06T06", "07T06", "Turnaround");
    expect(outageLine([next], now)).toEqual({
      current: false,
      text: "Planned outage 06 Oct 06:00 to 07 Oct 06:00",
    });
    expect(outageLine([on("01T06", "05T12", "Turnaround")], now)).toBeNull();
  });
});

describe("the limits of an outage", () => {
  const now = Date.parse("2026-10-05T12:00:00Z");
  const check = (start: number, end: number, reason = "Turnaround") =>
    Object.keys(
      outageProblems({ start: new Date(now + start), end: new Date(now + end), reason }, now),
    );

  it("are those of the server", () => {
    expect(check(0, DAY)).toEqual([]);
    expect(check(-DAY, 89 * DAY)).toEqual([]);
    expect(check(-DAY - HOUR, DAY)).toEqual(["start"]);
    expect(check(DAY, DAY)).toEqual(["end"]);
    expect(check(-2 * HOUR, -HOUR)).toEqual(["end"]);
    expect(check(0, 90 * DAY + HOUR)).toEqual(["end"]);
    expect(check(0, DAY, " ")).toEqual(["reason"]);
    expect(check(NaN, NaN)).toEqual(["start", "end"]);
  });

  it("let it only grow when it is extended", () => {
    const end = Date.parse(OUTAGE.end_at);
    const start = Date.parse(OUTAGE.start_at);
    expect(extensionProblem(OUTAGE, new Date(end))).not.toBeNull();
    expect(extensionProblem(OUTAGE, new Date(end + HOUR))).toBeNull();
    expect(extensionProblem(OUTAGE, new Date(start + 90 * DAY + HOUR))).not.toBeNull();
  });
});

describe("planned outages on the Units page", () => {
  const list = () => screen.findByRole("table", { name: "Current and coming planned outages" });

  it("ends the one under way and cancels the coming one", async () => {
    const { calls, user } = open("/units", [OUTAGE, COMING]);
    const table = await list();
    const unit = within(table).getByRole("row", { name: /Ammonia unit/ });
    expect(unit).toHaveTextContent("Under way, 4 d left");
    expect(within(unit).getByRole("link", { name: "Ammonia unit" })).toHaveAttribute(
      "href",
      "/units/5",
    );
    await user.click(within(unit).getByRole("button", { name: /^Actions/ }));
    expect(screen.queryByRole("menuitem", { name: "Cancel" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("menuitem", { name: "End now" }));
    await user.click(screen.getByRole("button", { name: "End now" }));
    await waitFor(() => expect(calls.some((c) => c.path === "/outages/3/end")).toBe(true));

    const pump = within(await list()).getByRole("row", { name: /P-104A/ });
    expect(within(pump).getByRole("link")).toHaveAttribute("href", "/assets/7");
    await user.click(within(pump).getByRole("button", { name: /^Actions/ }));
    expect(screen.queryByRole("menuitem", { name: "End now" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("menuitem", { name: "Cancel" }));
    await user.click(screen.getByRole("button", { name: "Cancel the outage" }));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE")).toBe(true));
  });

  it("extends one to a later end only", async () => {
    const { calls, user } = open("/units", [OUTAGE]);
    await user.click(within(await list()).getByRole("button", { name: /^Actions/ }));
    await user.click(screen.getByRole("menuitem", { name: "Extend" }));
    const dialog = screen.getByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Extend" }));
    expect(within(dialog).getByText("The new end must be later.")).toBeVisible();
    const end = within(dialog).getByLabelText("Planned end");
    await user.clear(end);
    await user.type(end, `${inDays(6).slice(0, 10)}T06:00`);
    await user.click(within(dialog).getByRole("button", { name: "Extend" }));
    await waitFor(() =>
      expect(calls.find((c) => c.method === "PATCH")?.body).toEqual({
        end_at: `${inDays(6).slice(0, 10)}T06:00:00.000Z`,
      }),
    );
  });

  it("gives no action on an outage of a place above the user's", async () => {
    open("/units", [{ ...OUTAGE, can_change: false }]);
    expect(within(await list()).queryByRole("button")).not.toBeInTheDocument();
  });

  it("says when none is planned", async () => {
    open("/units", []);
    expect(await screen.findByText("No outage planned.")).toBeVisible();
  });
});

describe("planning an outage", () => {
  it("is done from the page of the unit", async () => {
    const { calls, user } = open("/units/5", []);
    await user.click(await screen.findByRole("button", { name: "Actions for SA-AMM" }));
    await user.click(screen.getByRole("menuitem", { name: "Plan an outage" }));
    const dialog = screen.getByRole("dialog", { name: "Plan an outage of Ammonia unit" });
    const save = within(dialog).getByRole("button", { name: "Plan outage" });
    await user.click(save);
    expect(within(dialog).getByText("Enter the planned end.")).toBeVisible();
    expect(within(dialog).getByText("Enter the reason.")).toBeVisible();
    expect(calls.some((c) => c.method === "POST")).toBe(false);
    const end = `${inDays(5).slice(0, 10)}T06:00`;
    await user.type(within(dialog).getByLabelText(/^Planned end/), end);
    await user.type(within(dialog).getByLabelText(/^Reason/), "Turnaround");
    await user.click(save);
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    const body = calls.find((c) => c.path === "/assets/5/outages")!.body;
    expect(body).toMatchObject({ end_at: `${end}:00.000Z`, reason: "Turnaround" });
  });

  it("drops a refusal once the entry it was about changes", async () => {
    const title = "Ammonia unit already has a planned outage from 02 Jan 06:00 to 03 Jan 06:00";
    const { user } = open("/units/5", [], "operator", {
      "POST /assets/5/outages": () => ({ status: 400, body: { status: 400, title } }),
    });
    await user.click(await screen.findByRole("button", { name: "Actions for SA-AMM" }));
    await user.click(screen.getByRole("menuitem", { name: "Plan an outage" }));
    const dialog = screen.getByRole("dialog", { name: "Plan an outage of Ammonia unit" });
    const end = within(dialog).getByLabelText(/^Planned end/);
    await user.type(end, `${inDays(5).slice(0, 10)}T06:00`);
    await user.type(within(dialog).getByLabelText(/^Reason/), "Turnaround");
    await user.click(within(dialog).getByRole("button", { name: "Plan outage" }));
    expect(await within(dialog).findByText(title)).toBeVisible();
    await user.type(end, `${inDays(6).slice(0, 10)}T06:00`);
    expect(within(dialog).queryByText(title)).toBeNull();
  });

  it("is not offered to those who may not", async () => {
    open("/units/5", [OUTAGE], "viewer");
    expect(await screen.findByText(/Planned outage until /)).toBeVisible();
    expect(screen.queryByRole("button", { name: /^Actions/ })).not.toBeInTheDocument();
  });

  it("is said once on the page of an equipment below the unit", async () => {
    const pump = ASSETS.find((a) => a.id === 7)!;
    const model = MODELS.find((m) => m.asset_code === "P-104A")!;
    const { calls } = open("/assets/7", [OUTAGE], "operator", {
      "GET /assets/7": () => ({
        status: 200,
        body: assetPage(pump, {
          band: "Not running",
          models: [
            {
              model_id: 2,
              name: "main",
              band: "Not running",
              health: null,
              status: "Not running",
              reason: null,
              last_cycle: null,
            },
          ],
        }),
      }),
      "GET /models/2": () => ({
        status: 200,
        body: {
          ...model,
          versions: [],
          alert_rules: [],
          approval_required: false,
          runtime: {
            ...model.runtime,
            status: "Not running",
            reason: "Planned outage until 25 Oct 06:00",
          },
        },
      }),
      "GET /models/2/status-periods": () => ({ status: 200, body: [] }),
      "GET /forecasts": () => ({ status: 200, body: [] }),
      "GET /assets/7/loops": () => ({ status: 200, body: { loops: [], instruments: [] } }),
    });
    expect(await screen.findByText(/Planned outage until /)).toBeVisible();
    await screen.findByText(/Not running since/);
    expect(screen.getAllByText(/Planned outage/)).toHaveLength(1);
    expect(calls.find((c) => c.path === "/outages")!.query.get("asset_id")).toBe("7");
    expect(screen.getByRole("button", { name: "Actions for P-104A" })).toBeVisible();
  });
});

describe("outages and the periods of a model", () => {
  const at = (text: string) => Date.parse(`${text}:00Z`);

  it("leave out what lies inside the periods, and count once where they overlap", () => {
    const draft = {
      training: [{ start: "2026-09-01T00:00", end: "2026-09-21T00:00" }],
      validation: { start: "2026-09-21T00:00", end: "2026-09-28T00:00" },
    } as BuilderDraft;
    const unit = {
      ...OUTAGE,
      start_at: "2026-08-30T00:00:00Z",
      end_at: "2026-09-03T00:00:00Z",
    };
    const later = { ...OUTAGE, start_at: "2026-09-28T00:00:00Z", end_at: inDays(400) };
    expect(leftOutOf(draft, [], [unit, later]).outages).toEqual([
      { from: at("2026-09-01T00:00"), to: at("2026-09-03T00:00"), reason: "Turnaround" },
    ]);
    const spans = [
      { from: 2, to: 6 },
      { from: 4, to: 7 },
      { from: 5, to: 6 },
    ];
    expect(timeLeft(0, 10, spans)).toBe(5);
    expect(timeLeft(3, 5, spans)).toBe(0);
  });
});
