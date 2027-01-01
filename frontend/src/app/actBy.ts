import type { Forecast } from "../api/forecasts";
import { dayText, formatDay, toZoneInput } from "./format";

const HORIZON_H = 720; // PHI-001 §12.2

/** When the work must start at the latest, as the server gives it with a case and an action. */
export interface Deadline {
  act_by?: string | null; // YYYY-MM-DD
  limit_at?: string | null;
  lead_days?: number | null;
}

/** The same rule for a forecast without a case: the earliest end of its range, less the days
 * for parts and crew. */
export function deadlineOf(f: Forecast | undefined, leadDays: number | null | undefined): Deadline {
  if (!f?.valid || f.lower_h === null || f.lower_h > HORIZON_H) return {};
  const limit = Date.parse(f.at) + f.lower_h * 3_600_000;
  return {
    act_by: toZoneInput(new Date(limit - (leadDays ?? 0) * 86_400_000)).slice(0, 10),
    limit_at: new Date(limit).toISOString(),
    lead_days: leadDays ?? null,
  };
}

const today = () => toZoneInput(new Date()).slice(0, 10);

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
