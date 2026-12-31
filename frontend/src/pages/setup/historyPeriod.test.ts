import { expect, it } from "vitest";

import { periodOf } from "./historyPeriod";

const NOW = Date.parse("2026-12-31T08:00:00Z");

it("reads whole days of the plant, and never ahead of now", () => {
  expect(periodOf("2026-10-01", "2026-10-02", NOW, "Asia/Dubai")).toEqual({
    start: "2026-09-30T20:00:00.000Z",
    end: "2026-10-02T20:00:00.000Z",
  });
  expect(periodOf("2026-12-31", "2026-12-31", NOW, "Asia/Dubai")?.end).toBe(
    "2026-12-31T08:00:00.000Z",
  );
  expect(periodOf("2026-10-03", "2026-10-02", NOW, "UTC")).toBeNull();
  expect(periodOf("", "2026-10-02", NOW, "UTC")).toBeNull();
});
