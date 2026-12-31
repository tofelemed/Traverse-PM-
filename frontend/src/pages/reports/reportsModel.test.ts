import { expect, it } from "vitest";

import { axisTop, lastYear, monthText } from "./reportsModel";

it("covers twelve calendar months of the plant", () => {
  expect(lastYear(new Date("2026-12-31T21:00:00Z"), "Asia/Dubai").start).toBe(
    "2026-01-31T20:00:00.000Z", // it is January 2027 in the plant
  );
  expect(lastYear(new Date("2026-12-31T08:00:00Z"), "UTC").start).toBe("2026-01-01T00:00:00.000Z");
});

it("writes months and picks round axes", () => {
  expect(monthText("2026-10")).toBe("Oct 2026");
  expect(monthText("2026-10", true)).toBe("Oct");
  expect(axisTop([0.3, null], 1)).toBe(1);
  expect(axisTop([3.2], 1)).toBe(4);
  expect(axisTop([12], 2)).toBe(20);
});
