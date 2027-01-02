import { describe, expect, it } from "vitest";

import { chartEvents } from "../app/chartEvents";
import type { Alert } from "../api/types";
import {
  dataGaps,
  gapThreshold,
  MIN_SPAN,
  clampWin,
  diZones,
  healthZones,
  panWin,
  timeTicks,
  valueAt,
  zoneLimits,
  zoneRanges,
  zoomWin,
} from "./chartModel";

const H = 3_600_000;
const extent = { from: 0, to: 100 * H };

describe("chart window", () => {
  it("zooms around a moment and never leaves the period", () => {
    const w = zoomWin(extent, 0.5, 50 * H, extent);
    expect(w).toEqual({ from: 25 * H, to: 75 * H });
    expect(zoomWin(w, 4, 50 * H, extent)).toEqual(extent);
  });

  it("keeps at least half an hour in view", () => {
    const w = zoomWin(extent, 0.000001, 10 * H, extent);
    expect(w.to - w.from).toBe(MIN_SPAN);
  });

  it("moves the window and stops at the ends", () => {
    const w = { from: 10 * H, to: 30 * H };
    expect(panWin(w, 0.5, extent)).toEqual({ from: 20 * H, to: 40 * H });
    expect(panWin(w, -5, extent)).toEqual({ from: 0, to: 20 * H });
    expect(clampWin({ from: 90 * H, to: 130 * H }, extent)).toEqual({ from: 60 * H, to: 100 * H });
  });

  it("puts round ticks inside the window", () => {
    const ticks = timeTicks({ from: 0, to: 24 * H }, 6);
    expect(ticks.length).toBeGreaterThanOrEqual(4);
    expect(ticks.every((t) => t % H === 0 && t >= 0 && t <= 24 * H)).toBe(true);
  });

  it("puts day marks at the plant's midnight", () => {
    const w = { from: Date.parse("2026-10-18T09:13:00Z"), to: Date.parse("2026-10-25T09:13:00Z") };
    const ticks = timeTicks(w, 7, "Asia/Dubai"); // four hours before UTC
    expect(ticks).toHaveLength(7);
    expect(ticks.map((t) => new Date(t).toISOString().slice(11, 16))).toEqual(
      Array(7).fill("20:00"),
    );
  });

  it("keeps them at midnight when summer time begins or ends", () => {
    const days = (from: string, to: string) =>
      timeTicks({ from: Date.parse(from), to: Date.parse(to) }, 4, "Europe/Amsterdam").map((t) =>
        new Date(t).toISOString().slice(0, 16),
      );
    expect(days("2026-10-23T10:00Z", "2026-10-27T10:00Z")).toEqual([
      "2026-10-23T22:00",
      "2026-10-24T22:00", // 25 October has 25 hours
      "2026-10-25T23:00",
      "2026-10-26T23:00",
    ]);
    // 29 March has no 02:00 to 03:00: no mark there, and none twice.
    const hours = days("2026-03-29T00:00Z", "2026-03-29T04:00Z");
    expect(hours).toEqual([
      "2026-03-29T00:00",
      "2026-03-29T01:00",
      "2026-03-29T02:00",
      "2026-03-29T03:00",
      "2026-03-29T04:00",
    ]);
  });
});

describe("value at the cursor", () => {
  const pts: [number, number | null][] = [
    [0, 1],
    [10, 2],
    [20, null],
    [30, 4],
  ];

  it("takes the nearest point within the tolerance", () => {
    expect(valueAt(pts, 11, 5)).toBe(2);
    expect(valueAt(pts, 27, 5)).toBe(4);
    expect(valueAt(pts, 21, 5)).toBeNull(); // the point there has no value
    expect(valueAt(pts, 80, 5)).toBeNull(); // nothing near
  });
});

describe("value zones", () => {
  it("split the Deviation Index at the warning and alert limits", () => {
    const [ok, watch, alert] = diZones(15, 25);
    expect([ok!.lo, ok!.hi, watch!.lo, watch!.hi, alert!.lo]).toEqual([0, 15, 15, 25, 25]);
    // Healthy is never green (PHI-001 §8.4).
    expect([ok!.tone, watch!.tone, alert!.tone]).toEqual(["neutral", "warning", "danger"]);
  });

  it("place the same limits on the Health Score (alert limit at 50)", () => {
    const [ok, watch, alert] = healthZones(15, 25);
    expect(ok!.lo).toBeCloseTo(70); // 100 × (1 − 15 / 50)
    expect(watch!.lo).toBe(50);
    expect(alert!.hi).toBe(50);
  });
});

describe("chart events", () => {
  const alert = {
    id: 7,
    kind: "di",
    tag: null,
    severity: "Alert",
    priority: "P1",
    raised_at: "2026-11-20T10:00:00Z",
    ack_at: "2026-11-20T11:00:00Z",
    cleared_at: "2026-11-21T10:00:00Z",
    closed_at: null,
    case_number: "C-0002",
  } as unknown as Alert;

  it("turns an alert into raised, acknowledged and back-to-normal markers", () => {
    const events = chartEvents({ alerts: [alert], now: Date.parse("2026-11-22T00:00:00Z") });
    expect(events.map((e) => e.kind)).toEqual(["alert", "ack", "cleared"]);
    expect(events[0]!.until).toBe(Date.parse("2026-11-21T10:00:00Z"));
    expect(events[0]!.href).toBe("/alerts?alert=7");
    expect(events[0]!.detail).toBe("P1, in case C-0002");
    expect(events[2]!.detail).toBe("after 24 h");
  });

  it("names a sensor as the pages do", () => {
    const sensor = { ...alert, kind: "sensor", tag: "K101.TI1012.PV" } as Alert;
    const now = Date.parse("2026-11-22T00:00:00Z");
    expect(chartEvents({ alerts: [sensor], now })[0]!.title).toBe("A-7 TI-1012");
  });

  it("runs an alert that has not cleared up to now", () => {
    const now = Date.parse("2026-11-22T00:00:00Z");
    const open = { ...alert, ack_at: null, cleared_at: null } as Alert;
    expect(chartEvents({ alerts: [open], now })[0]!.until).toBe(now);
  });
});

describe("data gaps", () => {
  const minute = 60_000;
  const run = (from: number, n: number) =>
    Array.from({ length: n }, (_, i) => [from + i * minute, i] as [number, number]);

  it("joins one-minute cycles and breaks where nothing was scored for hours", () => {
    const pts = [...run(0, 30), ...run(20 * 60 * minute, 30)];
    const gap = gapThreshold(pts);
    expect(gap).toBe(5 * minute);
    expect(dataGaps(pts, gap)).toEqual([[29 * minute, 20 * 60 * minute]]);
  });

  it("finds no gap in an even series", () => {
    const pts = run(0, 100);
    expect(dataGaps(pts, gapThreshold(pts))).toEqual([]);
  });
});

describe("vibration zones", () => {
  it("names the ranges between the boundaries that are given", () => {
    const names = (z: Parameters<typeof zoneRanges>[0]) =>
      zoneRanges(z).map((r) => [r.label, r.tone]);
    expect(names({ zone_ab: 2, zone_bc: 4, zone_cd: 7 })).toEqual([
      ["Zone A", "neutral"],
      ["Zone B", "neutral"],
      ["Zone C", "warning"],
      ["Zone D", "danger"],
    ]);
    expect(names({ zone_cd: 7 })).toEqual([
      ["A/B/C", "neutral"],
      ["Zone D", "danger"],
    ]);
    expect(names({ zone_bc: 4 })).toEqual([
      ["A/B", "neutral"],
      ["C/D", "warning"],
    ]);
    expect(names({})).toEqual([]);
  });

  it("draws the boundary of zone C as the warning and of zone D as the alert", () => {
    expect(zoneLimits({ zone_ab: null, zone_bc: 4, zone_cd: 7 })).toEqual([
      { value: 4, cls: "lw", label: "Zone limit B/C" },
      { value: 7, cls: "la", label: "Zone limit C/D" },
    ]);
  });

  it("draws only the next boundary above the readings", () => {
    const z = { zone_ab: 2, zone_bc: 4, zone_cd: 7 };
    expect(zoneLimits(z, 2.5).map((l) => l.value)).toEqual([2, 4]);
    expect(zoneLimits(z, 4.5).map((l) => l.value)).toEqual([2, 4, 7]);
  });
});
