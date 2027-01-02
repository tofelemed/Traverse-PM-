import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { Forecast } from "../api/forecasts";
import { actByReason, actByText, actByTone, deadlineOf, latestStart, timeLeft } from "./actBy";
import { setDisplayTimeZone } from "./timeRange";

const forecast = (lower_h: number | null, valid = true) =>
  ({ valid, lower_h, median_h: lower_h, upper_h: lower_h, at: "2027-01-01T12:00:00Z" }) as Forecast;

describe("latest date to act", () => {
  beforeEach(() => vi.useFakeTimers({ now: Date.parse("2027-01-01T12:00:00Z") }));
  afterEach(() => vi.useRealTimers());

  it("is the earliest end of the forecast less the days for parts and crew", () => {
    const d = deadlineOf(forecast(240), 6);
    expect(d.act_by).toBe("2027-01-05");
    expect(actByText(d)).toBe("5 Jan");
    expect(actByReason(d)).toBe("Limit 11 Jan at the earliest, 6 days for parts and crew");
    expect(actByReason(deadlineOf(forecast(240), null))).toContain("not set");
  });

  it("gives no date without a limit within the horizon", () => {
    for (const f of [undefined, forecast(null), forecast(721), forecast(10, false)])
      expect(actByText(deadlineOf(f, 6))).toBeNull();
  });

  it("is marked when the day has come, or when the work is planned after it", () => {
    const d = deadlineOf(forecast(240), 6);
    expect(actByTone(d, "2027-01-05")).toBeNull();
    expect(actByTone(d, "2027-01-06")).toBe("warning");
    const late = deadlineOf(forecast(48), 6);
    expect(actByText(late)).toBe("Now");
    expect(actByTone(late)).toBe("danger");
  });

  it("counts days of the calendar when the clocks change", () => {
    setDisplayTimeZone("Europe/Berlin");
    expect(latestStart(Date.parse("2027-03-29T00:30:00+02:00"), 2)).toBe("2027-03-27");
    setDisplayTimeZone("UTC");
  });
});

it("counts the hours of a forecast from now", () => {
  const f = { at: "2027-01-01T00:00:00Z", lower_h: 28.5, median_h: 33, upper_h: null };
  const later = Date.parse("2027-01-01T23:30:00Z");
  expect(timeLeft(f, later)).toEqual({ lower: 5, median: 9.5, upper: null });
  const passed = { ...f, lower_h: 0, median_h: 0, upper_h: 0 };
  expect(timeLeft(passed, later)).toEqual({ lower: 0, median: 0, upper: 0 });
});
