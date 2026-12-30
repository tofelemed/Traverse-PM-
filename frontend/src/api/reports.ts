import { api } from "./client";

/** Case-history performance indicators (PHI-001 §13.2, the reports screen). */
export interface Indicators {
  start: string;
  end: string;
  scope: string | null;
  alerts: number;
  false_alerts: number;
  false_share: number | null;
  model_weeks: number;
  false_per_model_week: number | null;
  false_target: number;
  cases_closed: number;
  true_findings: number;
  median_lead_h: number | null;
  lead_cases: number;
  accuracy: number | null;
  ranked: number;
  median_cycle_h: number | null;
  avoided: number;
}

export function fetchIndicators(
  scope: string | null,
  days: number,
  signal?: AbortSignal,
): Promise<Indicators> {
  const end = new Date();
  const start = new Date(end.getTime() - days * 86_400_000);
  return api<Indicators>("/reports/indicators", {
    query: { scope, start: start.toISOString(), end: end.toISOString() },
    signal,
  });
}
