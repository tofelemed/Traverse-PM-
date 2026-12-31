import { sentence } from "../../app/sentence";
import type { PlannedAction } from "../../api/cases";
import { formatDay } from "../../app/format";
import { HORIZON_H, intervalText } from "../diagnostics/forecastModel";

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

/** The soonest limit of the case's alerts, as the forecast gave it. */
export function limitText(a: PlannedAction): string {
  if (a.forecast_urgency === null || a.forecast_lower_h === null) return "No limit forecast";
  if (a.forecast_lower_h > HORIZON_H) return "Not within 30 days";
  return `${a.forecast_urgency}, ${intervalText(a.forecast_lower_h, a.forecast_upper_h)}`;
}

/** The same in the width of a table cell; the full wording is on the cell's tooltip. */
export function limitShort(a: PlannedAction): string {
  if (a.forecast_urgency === null || a.forecast_lower_h === null) return "—";
  if (a.forecast_lower_h > HORIZON_H) return "Over 30 days";
  return sentence(intervalText(a.forecast_lower_h, a.forecast_upper_h));
}

/** A calendar date has no time zone: it is read at midday UTC and written in UTC. */
export function dayText(day: string): string {
  return formatDay(new Date(`${day}T12:00:00Z`), "UTC");
}
