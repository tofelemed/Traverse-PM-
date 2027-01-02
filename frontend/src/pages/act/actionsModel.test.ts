import { expect, it } from "vitest";

import type { PlannedAction } from "../../api/cases";
import { limitText, planOf } from "./actionsModel";

const NOW = Date.parse("2026-12-31T08:00:00Z");
const action = (over: Partial<PlannedAction>) =>
  ({
    due: null,
    overdue: false,
    owner_id: 1,
    forecast_urgency: null,
    forecast_lower_h: null,
    forecast_upper_h: null,
    ...over,
  }) as PlannedAction;

it("counts what a planner has to look at", () => {
  const plan = planOf(
    [
      action({ due: "2026-12-30", overdue: true }),
      action({ due: "2027-01-05" }),
      action({ due: "2027-02-01", owner_id: null }),
      action({}),
    ],
    NOW,
  );
  expect(plan).toEqual({ all: 4, overdue: 1, week: 1, undated: 1, unowned: 1 });
});

it("states the time to limit, or that there is none", () => {
  expect(limitText(action({}))).toBe("No limit forecast");
  expect(
    limitText(action({ forecast_urgency: "High", forecast_lower_h: 96, forecast_upper_h: 144 })),
  ).toMatch(/^High, 4/);
  const old = { forecast_lower_h: 5, forecast_upper_h: 14, forecast_at: "2026-12-30T08:00:00Z" };
  expect(limitText(action({ forecast_urgency: "Immediate", ...old }))).toBe(
    "Immediate, 5–14 h, forecast of 30 Dec 08:00",
  );
  expect(limitText(action({ forecast_urgency: "Low", forecast_lower_h: 2000 }))).toBe(
    "Not within 30 days",
  );
});
