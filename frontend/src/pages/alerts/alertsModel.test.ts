import { describe, expect, it } from "vitest";

import type { Forecast } from "../../api/forecasts";
import type { Alert } from "../../api/types";
import { deadlineOf } from "../../app/actBy";
import { alertText, plainReason } from "../../app/words";
import { ALERTS } from "../../test/fakeApi";
import {
  applicable,
  byUrgency,
  groupByEquipment,
  soonestLimit,
  loadSaved,
  modelText,
  ruleText,
  persistenceText,
  proposedDue,
  readFilter,
  storeSaved,
  closedFilter,
  toApiFilter,
  wantsClosed,
  shelveChoices,
  writeFilter,
} from "./alertsModel";

const base = ALERTS[0] as unknown as Alert;
const alert = (extra: Partial<Alert>): Alert => ({ ...base, ...extra });

describe("filters in the URL", () => {
  it("reads, ignores unknown values and writes back without touching other parameters", () => {
    const params = new URLSearchParams(
      "state=Shelved&state=Bogus&priority=P1&severity=Alert&kind=sensor&scope=SA-AMM&closed=true&sort=newest&range=24h&urgency=High&urgency=Soon&case=no",
    );
    const filter = readFilter(params);
    expect(filter).toEqual({
      scope: "SA-AMM",
      states: ["Shelved"],
      priorities: ["P1"],
      severities: ["Alert"],
      kind: "sensor",
      urgencies: ["High"],
      hasCase: "no",
      closed: true,
      sort: "newest",
    });
    expect(readFilter(new URLSearchParams("sort=bogus")).sort).toBe("default");
    const written = writeFilter(params, { ...filter, priorities: [], closed: false });
    expect(written.get("range")).toBe("24h");
    expect(written.getAll("priority")).toEqual([]);
    expect(written.has("closed")).toBe(false);
    expect(toApiFilter(filter)).toMatchObject({
      asset: "SA-AMM",
      kind: "sensor",
      urgencies: ["High"],
      hasCase: false,
      sort: "newest",
    });
    expect(written.getAll("urgency")).toEqual(["High"]);
    expect(written.get("case")).toBe("no");
    expect(writeFilter(params, { ...filter, sort: "default" }).has("sort")).toBe(false);
  });

  it("asks for closed alerts apart, in an order that means something for them", () => {
    const read = (query: string) => readFilter(new URLSearchParams(query));
    expect(toApiFilter(read("closed=true")).includeClosed).toBeUndefined();
    expect(wantsClosed(read("closed=true"))).toBe(true);
    expect(wantsClosed(read(""))).toBe(false);
    expect(wantsClosed(read("closed=true&state=Shelved"))).toBe(false); // none of them is closed
    const closed = (query: string) => closedFilter(read(`closed=true&${query}`));
    expect(closed("sort=urgency&priority=P1")).toMatchObject({
      includeClosed: true,
      states: ["Normal"],
      priorities: ["P1"],
      severities: ["Alert"],
      sort: "newest",
    });
    expect(closed("sort=oldest").sort).toBe("oldest");
  });

  it("lists alerts, or on the watch list warnings", () => {
    const read = (query: string) => readFilter(new URLSearchParams(query));
    expect(toApiFilter(read("")).severities).toEqual(["Alert"]);
    expect(toApiFilter(read("severity=Warning")).severities).toEqual(["Warning"]);
  });

  it("keeps saved filters per user", () => {
    storeSaved("ann", [{ name: "My P1s", query: "priority=P1" }]);
    expect(loadSaved("ann")).toEqual([{ name: "My P1s", query: "priority=P1" }]);
    expect(loadSaved("bob")).toEqual([]);
    localStorage.setItem("pmp.alertFilters.eve", "not json");
    expect(loadSaved("eve")).toEqual([]);
  });
});

describe("rows and actions", () => {
  it("shows persistence, but not while shelved or out of service", () => {
    expect(persistenceText(alert({ persistence_n: 4, persistence_m: 5 }))).toBe("4 of 5");
    expect(persistenceText(alert({ state: "Shelved" }))).toBe("—");
    expect(persistenceText(alert({ persistence_n: null }))).toBe("—");
  });

  it("names the model, version and rule", () => {
    expect(modelText(alert({ kind: "sensor", tag: "P104A.TI1044.PV", version: 3 }))).toBe(
      "K-101 TI-1044, model v3",
    );
    expect(modelText(alert({ kind: "di", version: 1 }))).toBe("K-101 DI, model v1");
  });

  it("gives each action the selected alerts that take it", () => {
    const unack = alert({ id: 1, state: "Active-Unacknowledged" });
    const acked = alert({ id: 2, state: "Active-Acknowledged" });
    const shelved = alert({ id: 3, state: "Shelved" });
    const rtn = alert({ id: 4, state: "RTN-Unacknowledged" });
    const warning = alert({ id: 5, state: "Active-Unacknowledged", severity: "Warning" });
    expect(applicable([unack, acked, shelved, rtn, warning])).toEqual({
      ack: [unack, rtn], // nobody acknowledges a warning
      shelve: [unack, acked, warning],
      unshelve: [shelved],
    });
    expect(applicable([])).toEqual({ ack: [], shelve: [], unshelve: [] });
  });

  it("leads a group with its most urgent alert, not with an acknowledged one", () => {
    const di = alert({ id: 1, asset_id: 7, kind: "di", state: "Active-Acknowledged" });
    const sensor = alert({
      id: 2,
      asset_id: 7,
      kind: "sensor",
      state: "Active-Unacknowledged",
      priority: "P3",
    });
    const other = alert({ id: 3, asset_id: 8 });
    expect(groupByEquipment([di, other, sensor])).toEqual([
      { lead: sensor, rest: [di] },
      { lead: other, rest: [] },
    ]);
    const urgent = { ...sensor, id: 4, priority: "P1" } as Alert;
    expect([sensor, urgent].sort(byUrgency)[0]).toBe(urgent);
  });

  it("shows the soonest limit of a closed group", () => {
    const none = alert({ id: 1, forecast_urgency: null, forecast_lower_h: null });
    const far = alert({ id: 2, forecast_urgency: "Medium", forecast_lower_h: 200 });
    const near = alert({ id: 3, forecast_urgency: "Medium", forecast_lower_h: 180 });
    const held = alert({
      id: 4,
      forecast_urgency: "Immediate",
      held_until: "2027-01-09T00:00:00Z",
    });
    expect(soonestLimit([none, far, near, held])).toBe(near);
    expect(soonestLimit([none])).toBe(none);
  });

  it("offers a due date by priority, or before the forecast limit", () => {
    const now = Date.parse("2027-01-01T00:00:00Z");
    const calm = alert({ limit_at: null });
    expect(proposedDue([calm], "P1", now)).toBe("2027-01-04");
    expect(proposedDue([calm], "P2", now)).toBe("2027-01-08");
    expect(proposedDue([calm], "P4", now)).toBe("2027-01-15");
    const soon = alert({ limit_at: "2027-01-03T00:00:00Z" });
    expect(proposedDue([calm, soon], "P2", now)).toBe("2027-01-03");
    const later = alert({ limit_at: "2027-01-11T00:00:00Z" });
    expect(proposedDue([later], "P2", now, 6)).toBe("2027-01-05");
    expect(proposedDue([later], "P2", now, 30)).toBe("2027-01-01"); // never in the past
  });

  it("offers no due date after the day to act by", () => {
    // A forecast of 08:30 with 84 h to go, opened at 14:00: it offered the 14th.
    const at = "2026-12-10T08:30:00Z";
    const limitAt = new Date(Date.parse(at) + 84 * 3_600_000).toISOString();
    const forecast = { at, valid: true, lower_h: 84, median_h: 90, upper_h: 99 } as Forecast;
    const opened = Date.parse("2026-12-10T14:00:00Z");
    for (const days of [0, 2]) {
      const offered = proposedDue([alert({ limit_at: limitAt })], "P3", opened, days);
      expect(offered).toBe(deadlineOf(forecast, days, opened).act_by);
    }
  });

  it("offers shelf lengths up to the configured maximum", () => {
    const seven = shelveChoices(7);
    expect(seven.at(-1)).toEqual([7 * 24 * 60, "7 days (the most allowed)"]);
    expect(seven.some(([m]) => m > 7 * 24 * 60)).toBe(false);
    expect(shelveChoices(1).map(([m]) => m)).toEqual([60, 240, 480, 1440]);
  });
});

describe("an alert that a fixed limit raised", () => {
  const zone = alert({
    kind: "sensor",
    tag: "K101.VI1012.PV",
    version: 3,
    condition_active: true,
    conditions: [
      { source: "zone", severity: "Alert", text: "Zone D, above 7.1 mm/s" },
      { source: "model", severity: "Warning", text: "" },
    ],
  });

  it("names the limit instead of the model", () => {
    expect(ruleText(zone)).toBe("VI-1012, zone D");
    expect(alertText(zone)).toBe("VI-1012 zone D, above 7.1 mm/s");
    expect(alertText({ ...zone, condition_active: false })).toBe("VI-1012 returned to normal");
  });

  it("keeps the words of the model's own alert when that is the worst", () => {
    const model = { ...zone, conditions: [...zone.conditions!].reverse() };
    expect(ruleText(model)).toBe("VI-1012, model v3");
    expect(alertText(model)).toMatch(/^VI-1012 residual above/);
  });
});

describe("why there is no state", () => {
  it("is said without the figures of the check", () => {
    expect(plainReason("Insufficient data: Coverage 0% (needs 70%)")).toBe(
      "Too few usable sensors",
    );
    expect(plainReason("Insufficient data: Required sensor not usable: TI-1012")).toBe(
      "Required sensor not usable",
    );
  });
});
