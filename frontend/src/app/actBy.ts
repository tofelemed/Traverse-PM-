import type { Forecast } from "../api/forecasts";
import { dayText, formatDay, toZoneInput } from "./format";

/** PHI-001 §12.2: forecasts look 30 days ahead. */
export const HORIZON_H = 720;

/** The hours of a forecast, counted from `now` instead of from its own time. Below 0 they have
 * gone by; they are all 0 when the limit was passed at the forecast already. */
export function timeLeft(
  f: Pick<Forecast, "at" | "lower_h" | "median_h" | "upper_h">,
  now = Date.now(),
): { lower: number | null; median: number | null; upper: number | null } {
  const gone = f.upper_h === 0 ? 0 : (now - Date.parse(f.at)) / 3_600_000;
  const left = (h: number | null) => (h === null ? null : h - gone);
  return { lower: left(f.lower_h), median: left(f.median_h), upper: left(f.upper_h) };
}

/** When the work must start at the latest, as the server gives it with a case and an action. */
export interface Deadline {
  act_by?: string | null; // YYYY-MM-DD
  limit_at?: string | null;
  lead_days?: number | null;
}

const dayOf = (at: number) => toZoneInput(new Date(at)).slice(0, 10);

/** The day the work must start to be done before a limit. In days of the calendar at the plant:
 * the day the clocks change has 23 or 25 hours. */
export function latestStart(limitAt: number, leadDays: number | null | undefined): string {
  const day = Date.parse(`${dayOf(limitAt)}T00:00:00Z`) - (leadDays ?? 0) * 86_400_000;
  return new Date(day).toISOString().slice(0, 10);
}

/** The same rule for a forecast without a case: the earliest end of its range, less the days
 * for parts and crew. */
export function deadlineOf(
  f: Forecast | undefined,
  leadDays: number | null | undefined,
  now = Date.now(),
): Deadline {
  const lower = f?.valid ? timeLeft(f, now).lower : null;
  if (!f || lower === null || lower > HORIZON_H) return {};
  const limit = Date.parse(f.at) + f.lower_h! * 3_600_000;
  return {
    act_by: latestStart(limit, leadDays),
    limit_at: new Date(limit).toISOString(),
    lead_days: leadDays ?? null,
  };
}

const today = () => dayOf(Date.now());

/** "28 Dec", or "Now" once that day has come. */
export function actByText(d: Deadline): string | null {
  if (!d.act_by) return null;
  return d.act_by <= today() ? "Now" : dayText(d.act_by);
}

/** How the date comes about. */
export function actByReason(d: Deadline): string | undefined {
  if (!d.limit_at) return undefined;
  const limit = `Limit ${formatDay(new Date(d.limit_at))} at the earliest`;
  return d.lead_days == null
    ? `${limit}, days for parts and crew not set`
    : `${limit}, ${d.lead_days} day${d.lead_days === 1 ? "" : "s"} for parts and crew`;
}

/** Too late: the day has come, or the work is planned for after it. */
export function actByTone(d: Deadline, due?: string | null): "danger" | "warning" | null {
  if (!d.act_by) return null;
  if (d.act_by <= today()) return "danger";
  return due && due > d.act_by ? "warning" : null;
}
