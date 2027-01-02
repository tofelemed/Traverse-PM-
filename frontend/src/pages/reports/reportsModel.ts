import type { OpenRisk } from "../../api/reports";
import { fromZoneInput, toZoneInput } from "../../app/format";
import { medianText } from "../diagnostics/forecastModel";

/** "1 alert", "42 alerts". */
export const count = (n: number, one: string) => `${n} ${one}${n === 1 ? "" : "s"}`;

export const percent = (v: number | null) => (v === null ? "n/a" : `${Math.round(v * 100)} %`);

/** Hours as "40 min", "12 h", "3.5 d"; a cycle under an hour is still a time, not "now". */
export const hours = (v: number | null) =>
  v === null ? "n/a" : v < 1 ? `${Math.max(1, Math.round(v * 60))} min` : medianText(v);

/** A lead time: below 0 the alert came after the DCS alarm or the failure. */
export const lead = (v: number | null) => (v !== null && v < 0 ? `${hours(-v)} late` : hours(v));

/** "AED 42,000"; the amount alone until the plant has a currency. */
export const money = (amount: number, currency: string | null) =>
  [currency, amount.toLocaleString("en-GB", { maximumFractionDigits: 0 })]
    .filter(Boolean)
    .join(" ");

export const rate = (v: number | null) =>
  v === null ? "n/a" : v.toLocaleString("en-GB", { maximumFractionDigits: 2 });

/** The columns of the open-risk matrix: how soon a limit may be reached. */
export const RISK_TIMES = [
  { key: "Immediate", label: "Within 1 day" },
  { key: "High", label: "Within 7 days" },
  { key: "Medium", label: "Within 30 days" },
  { key: "", label: "No limit in 30 days" },
  { key: "none", label: "No forecast" },
  { key: "held", label: "Planned outage" },
] as const;

export type RiskTime = (typeof RISK_TIMES)[number]["key"];

/** The column an equipment stands in. In a planned outage no limit comes nearer; without a
 * forecast nobody knows whether one is ahead. */
export const riskTime = (r: OpenRisk): RiskTime =>
  r.held_until ? "held" : (r.urgency ?? (r.forecast_at ? "" : "none"));

/** The columns shown: the last two only where there is such equipment. */
export const riskTimes = (risks: readonly OpenRisk[]) =>
  RISK_TIMES.filter(
    ({ key }) => (key !== "none" && key !== "held") || risks.some((r) => riskTime(r) === key),
  );

/** Its rows; equipment without a criticality only where there is some. */
export const riskLevels = (risks: readonly OpenRisk[]): string[] =>
  risks.some((r) => r.criticality === null) ? ["A", "B", "C", ""] : ["A", "B", "C"];

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** "2026-10" as "Oct 2026", or "Oct". */
export function monthText(key: string, short = false): string {
  const [year, month] = key.split("-");
  const name = MONTHS[Number(month) - 1] ?? key;
  return short ? name : `${name} ${year}`;
}

/** The last twelve calendar months of the plant, the current one up to now. */
export function lastYear(now: Date, zone?: string): { start: string; end: string } {
  const [year, month] = toZoneInput(now, zone).split("-").map(Number) as [number, number];
  const first = year * 12 + (month - 1) - 11;
  const at = `${Math.floor(first / 12)}-${String((first % 12) + 1).padStart(2, "0")}-01T00:00`;
  return { start: fromZoneInput(at, zone).toISOString(), end: now.toISOString() };
}

/** A round axis top at or above the largest value, with a round half. */
export function axisTop(values: readonly (number | null)[], atLeast: number): number {
  const most = Math.max(atLeast, ...values.map((v) => v ?? 0));
  const unit = 10 ** Math.floor(Math.log10(most));
  return ([1, 2, 4, 6, 8, 10].find((m) => m * unit >= most) ?? 10) * unit;
}
