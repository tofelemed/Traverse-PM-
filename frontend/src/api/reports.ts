import { api } from "./client";

const DAY = 86_400_000;

/** Case-history performance indicators (PHI-001 §13.2, the reports screen). */
export interface Indicators {
  start: string;
  end: string;
  scope: string | null;
  /** Alerts raised, warnings left out. */
  alerts: number;
  warnings: number;
  /** Of the alerts, those judged by a case or by hand. */
  judged: number;
  false_alerts: number;
  /** False alerts ÷ alerts judged. */
  false_share: number | null;
  model_weeks: number;
  false_per_model_week: number | null;
  false_target: number;
  cases_closed: number;
  true_findings: number;
  /** From the alert to the DCS alarm or the failure; below 0 when the alert came later. */
  median_lead_h: number | null;
  /** From the first deviation, which may have been a warning. */
  median_first_lead_h: number | null;
  lead_cases: number;
  detected_late: number;
  accuracy: number | null;
  ranked: number;
  median_cycle_h: number | null;
  avoided: number;
  failures_announced: number;
  failures_late: number;
  failures_missed: number;
  /** The sum of the values estimated for true findings. */
  value: number;
  valued: number;
  currency: string | null;
}

export type Grouping = "month" | "unit" | "type";

export interface Group {
  key: string;
  label: string;
  indicators: Indicators;
}

export interface RepeatedFinding {
  asset_id: number;
  asset_code: string;
  asset_name: string;
  mode_id: number;
  mode: string;
  count: number;
  failures: number;
  first_closed: string;
  last_closed: string;
  case_ids: number[];
}

function windowOf(days: number): { start: string; end: string } {
  const end = new Date();
  return { start: new Date(end.getTime() - days * DAY).toISOString(), end: end.toISOString() };
}

export function fetchBreakdown(
  by: Grouping,
  scope: string | null,
  period: { start: string; end: string } | number,
  signal?: AbortSignal,
): Promise<Group[]> {
  const window = typeof period === "number" ? windowOf(period) : period;
  return api<Group[]>("/reports/breakdown", { query: { by, scope, ...window }, signal });
}

export function fetchRepeatedFindings(
  scope: string | null,
  days: number,
  signal?: AbortSignal,
): Promise<RepeatedFinding[]> {
  return api<RepeatedFinding[]>("/reports/repeated-findings", {
    query: { scope, ...windowOf(days) },
    signal,
  });
}

export function fetchIndicators(
  scope: string | null,
  days: number,
  signal?: AbortSignal,
): Promise<Indicators> {
  return api<Indicators>("/reports/indicators", {
    query: { scope, ...windowOf(days) },
    signal,
  });
}
