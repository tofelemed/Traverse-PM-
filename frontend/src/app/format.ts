import { displayTimeZone } from "./timeRange";

/** Content conventions (PDS §3.3, §7): DD-Mon HH:MM in tables, ISO 8601 in tooltips. */

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

const formatters = new Map<string, Intl.DateTimeFormat>(); // slow to make, used for every cell

function parts(date: Date, timeZone: string): Record<string, string> {
  let formatter = formatters.get(timeZone);
  if (!formatter) {
    formatter = new Intl.DateTimeFormat("en-GB", {
      timeZone,
      year: "numeric",
      month: "numeric",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    });
    formatters.set(timeZone, formatter);
  }
  return Object.fromEntries(formatter.formatToParts(date).map((p) => [p.type, p.value]));
}

/** What a clock in the zone shows at a moment, written as if it were UTC (ms). */
export function wallTime(at: number, timeZone = displayTimeZone()): number {
  const p = parts(new Date(at), timeZone);
  const minute = Date.UTC(
    Number(p.year),
    Number(p.month) - 1,
    Number(p.day),
    Number(p.hour),
    Number(p.minute),
  );
  return minute + (at - Math.floor(at / 60_000) * 60_000);
}

/** The moment at which a clock in the zone shows `wall`; the earlier one when it does so twice. */
export function momentAt(wall: number, timeZone = displayTimeZone()): number {
  const day = 86_400_000;
  // The zone's offsets before and after a daylight-saving change near this time.
  const [before, after] = [wall - day, wall + day].map(
    (at) => wall - (wallTime(at, timeZone) - at),
  );
  const shown = [before!, after!].filter((at) => wallTime(at, timeZone) === wall);
  return shown.length ? Math.min(...shown) : before!; // none: the hour that the clock skips
}

/** "21 Oct 14:05" in the display time zone. */
export function formatDateTime(date: Date, timeZone = displayTimeZone()): string {
  if (!Number.isFinite(date.getTime())) return "—";
  const p = parts(date, timeZone);
  return `${p.day} ${MONTHS[Number(p.month) - 1]} ${p.hour}:${p.minute}`;
}

/** "14:05" in the display time zone. */
export function formatTime(date: Date, timeZone = displayTimeZone()): string {
  if (!Number.isFinite(date.getTime())) return "—";
  const p = parts(date, timeZone);
  return `${p.hour}:${p.minute}`;
}

/** "21 Oct" in the display time zone. */
export function formatDay(date: Date, timeZone = displayTimeZone()): string {
  if (!Number.isFinite(date.getTime())) return "—";
  const p = parts(date, timeZone);
  return `${Number(p.day)} ${MONTHS[Number(p.month) - 1]}`;
}

/** "21 Oct 2026" in the display time zone. */
export function formatDate(date: Date, timeZone = displayTimeZone()): string {
  if (!Number.isFinite(date.getTime())) return "—";
  const p = parts(date, timeZone);
  return `${Number(p.day)} ${MONTHS[Number(p.month) - 1]} ${p.year}`;
}

/** "5 Jan 1999 08:00" in the display time zone: for records, which may be years old. */
export function formatRecorded(date: Date, timeZone = displayTimeZone()): string {
  if (!Number.isFinite(date.getTime())) return "—";
  return `${formatDate(date, timeZone)} ${formatTime(date, timeZone)}`;
}

const pad = (n: number) => String(n).padStart(2, "0");

/** A moment as a datetime-local input value ("2026-10-21T14:05") in the display time zone. */
export function toZoneInput(date: Date, timeZone = displayTimeZone()): string {
  if (!Number.isFinite(date.getTime())) return "";
  const p = parts(date, timeZone);
  return `${p.year}-${pad(Number(p.month))}-${p.day}T${p.hour}:${p.minute}`;
}

/** The moment a datetime-local input value names in the display time zone (an invalid date
 * when the text is not a time). Wall times that occur twice take the earlier moment. */
export function fromZoneInput(text: string, timeZone = displayTimeZone()): Date {
  const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?$/.exec(text.trim());
  if (!m) return new Date(NaN);
  const n = (i: number) => Number(m[i] ?? 0);
  return new Date(momentAt(Date.UTC(n(1), n(2) - 1, n(3), n(4), n(5), n(6)), timeZone));
}

export function formatIso(date: Date): string {
  return date.toISOString();
}

/** DI to one decimal with "%". */
export function formatDi(di: number | null | undefined): string {
  return di === null || di === undefined ? "—" : `${di.toFixed(1)} %`;
}

/** An alert limit as an engineer would write it: at most three significant figures and
 * no trailing zeros beyond one decimal (21.0, 26.2, 4.39, 120). */
export function formatLimit(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  const rounded = Number(value.toPrecision(3));
  return Math.abs(rounded) >= 100
    ? rounded.toLocaleString("en-GB", { maximumFractionDigits: 0 })
    : rounded.toLocaleString("en-GB", { minimumFractionDigits: 1, maximumFractionDigits: 2 });
}

/** A limit as it was entered: 11250 is "11,250", not "11,300". */
export function formatEntered(value: number): string {
  return value.toLocaleString("en-GB", { maximumFractionDigits: 10 });
}

/** "3 h 20 min", "45 min", "2 d 4 h": what is left of a shelf, for example. */
export function formatDuration(ms: number): string {
  const minutes = Math.max(0, Math.round(ms / 60_000));
  const days = Math.floor(minutes / 1440);
  const hours = Math.floor((minutes % 1440) / 60);
  const mins = minutes % 60;
  if (days) return hours ? `${days} d ${hours} h` : `${days} d`;
  if (hours) return mins ? `${hours} h ${mins} min` : `${hours} h`;
  return `${mins} min`;
}

/** The name without the code, for a list that shows the code beside it. */
export function nameBeside(code: string, name: string): string {
  const rest = name
    .split(" ")
    .filter((word) => word !== code)
    .join(" ")
    .trim();
  return rest || name;
}

/** A calendar date has no time zone: it is read at midday UTC and written in UTC. */
export function dayText(day: string): string {
  return formatDay(new Date(`${day}T12:00:00Z`), "UTC");
}
