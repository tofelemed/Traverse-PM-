import type { PlannedAction } from "../../api/cases";
import { HORIZON_H } from "../../app/actBy";
import { intervalText, oldForecast } from "../diagnostics/forecastModel";

export type Planning = "all" | "overdue" | "week" | "undated" | "unowned";

const DAY = 86_400_000;

export function inView(a: PlannedAction, view: Planning, now: number): boolean {
  if (view === "overdue") return a.overdue;
  if (view === "week") return !a.overdue && !!a.due && Date.parse(a.due) - now <= 7 * DAY;
  if (view === "undated") return !a.due;
  if (view === "unowned") return a.owner_id === null;
  return true;
}

export function planOf(actions: readonly PlannedAction[], now: number): Record<Planning, number> {
  const count = (view: Planning) => actions.filter((a) => inView(a, view, now)).length;
  return {
    all: actions.length,
    overdue: count("overdue"),
    week: count("week"),
    undated: count("undated"),
    unowned: count("unowned"),
  };
}

/** The working hours of the actions, and how many of them have none estimated. */
export function hoursOf(actions: readonly PlannedAction[]): { sum: number; open: number } {
  const known = actions.flatMap((a) => (a.hours === null ? [] : [a.hours]));
  return { sum: known.reduce((a, b) => a + b, 0), open: actions.length - known.length };
}

/** The soonest limit of the case's alerts, from now. */
export function limitText(a: PlannedAction): string {
  if (a.forecast_urgency === null || a.forecast_lower_h === null) return "No limit forecast";
  if (a.forecast_lower_h > HORIZON_H) return "Not within 30 days";
  const left = `${a.forecast_urgency}, ${intervalText(a.forecast_lower_h, a.forecast_upper_h)}`;
  return [left, oldForecast(a.forecast_at)].filter(Boolean).join(", ");
}
