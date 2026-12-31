import { describe, expect, it } from "vitest";

import type { ModelHealth, SensorTrend } from "../../api/types";
import { excludedPeriods, linePoints, sensorLabel, worstModel } from "./assetModel";

describe("contributors and the sensor table", () => {
  it("labels sensors with the tag-style ID", () => {
    expect(
      sensorLabel({ source_name: "K101.TI1012.PV", description: "TI-1012 DE bearing temperature" }),
    ).toBe("TI-1012 DE bearing temperature");
    expect(sensorLabel({ source_name: "K101.ZI1015.PV", description: "" })).toBe("ZI-1015");
  });
});

describe("chart data", () => {
  const T0 = Date.parse("2026-10-20T00:00:00Z");
  const bucketed: SensorTrend = {
    tag_id: 1,
    source_name: "K101.TI1012.PV",
    start: "2026-10-20T00:00:00Z",
    end: "2026-10-27T00:00:00Z",
    raw: false,
    bucket_s: 600,
    source: "raw",
    ts: ["2026-10-20T00:00:00Z", "2026-10-20T00:10:00Z"],
    min: { actual: [70, 71], predicted: [70, 70] },
    max: { actual: [74, 72], predicted: [70, 70] },
  };

  it("draws buckets as their minimum then maximum, so spikes stay", () => {
    expect(linePoints(bucketed, "actual")).toEqual([
      [T0, 70],
      [T0 + 300_000, 74],
      [T0 + 600_000, 71],
      [T0 + 900_000, 72],
    ]);
  });

  it("shades periods not scored normally, and everything after a pause", () => {
    const shaded = excludedPeriods(
      [
        {
          start: "2026-10-20T01:00:00Z",
          end: "2026-10-20T02:00:00Z",
          status: "Outside operating mode",
          reason: null,
        },
      ],
      {
        status: "Paused",
        reason: null,
        since: "2026-10-20T06:00:00Z",
        last_cycle: null,
        version_id: 1,
        band: "Unknown",
        di: null,
        health: null,
      },
      Date.parse("2026-10-21T00:00:00Z"),
    );
    expect(shaded.map((p) => p.reason)).toEqual(["Outside operating mode", "Paused"]);
    expect(shaded[1]!.to).toBe(Date.parse("2026-10-21T00:00:00Z"));
  });
});

describe("several models on one equipment", () => {
  it("puts the worst first: by band, then by the lowest health", () => {
    const model = (name: string, band: string, health: number | null) =>
      ({ name, band, health }) as ModelHealth;
    const models = [
      model("a", "Healthy", 90),
      model("b", "Alert", 40),
      model("c", "Alert", 10),
      model("d", "Unknown", null),
    ];
    expect(worstModel(models)?.name).toBe("c");
    expect(worstModel([])).toBeUndefined();
  });
});
