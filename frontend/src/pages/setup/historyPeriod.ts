import { fromZoneInput } from "../../app/format";

const DAY = 86_400_000;

/** Whole days of the plant, first and last included; a last day of today ends now. */
export function periodOf(
  first: string,
  last: string,
  now: number,
  timeZone?: string,
): { start: string; end: string } | null {
  const start = fromZoneInput(`${first}T00:00`, timeZone).getTime();
  const lastDay = Date.parse(`${last}T00:00:00Z`);
  if (!Number.isFinite(start) || !Number.isFinite(lastDay)) return null;
  const next = new Date(lastDay + DAY).toISOString().slice(0, 10);
  const end = Math.min(fromZoneInput(`${next}T00:00`, timeZone).getTime(), now);
  if (start >= end) return null;
  return { start: new Date(start).toISOString(), end: new Date(end).toISOString() };
}
