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

/** An equipment with an active alert; of its alerts, the one with the nearest limit. */
export interface OpenRisk {
  asset_id: number;
  asset_code: string;
  asset_name: string;
  criticality: "A" | "B" | "C" | null;
  alert_id: number;
  priority: string | null;
  raised_at: string;
  /** The time of its forecast; null: none, or none with a trend towards a limit. */
  forecast_at: string | null;
  /** A limit may be reached within 1, 7 or 30 days; null: not within 30 days, or no forecast. */
  urgency: "Immediate" | "High" | "Medium" | null;
  limit_at: string | null;
  /** The open case that holds the alert. */
  case_id: number | null;
  case_number: string | null;
  /** Without one: another open case of the equipment. */
  other_case_id: number | null;
  other_case_number: string | null;
  lead_days: number | null;
  /** The latest day to start the work, YYYY-MM-DD. */
  act_by: string | null;
  /** In a planned outage until then: no limit comes nearer meanwhile. */
  held_until?: string | null;
}

/** What raised an alert: a model's Deviation Index, or one of its sensors. */
interface AlertSource {
  asset_id: number;
  asset_code: string;
  asset_name: string;
  model_id: number;
  model: string;
  /** In service, whose limits apply; null: none is. */
  version: number | null;
  sensor: string | null; // null: the Deviation Index
  alert_id: number; // the newest
}

/** Alerts as ISA-18.2 monitors them: the busiest sources, and those nobody can use. */
export interface AlertQuality {
  alerts: number;
  frequent: (AlertSource & { count: number; share: number; last_at: string })[];
  returning: (AlertSource & { returns: number; last_at: string })[];
  standing: (AlertSource & { since: string; state: string })[];
}

export function fetchAlertQuality(
  scope: string | null,
  days: number,
  signal?: AbortSignal,
): Promise<AlertQuality> {
  return api<AlertQuality>("/reports/alert-quality", {
    query: { scope, ...windowOf(days) },
    signal,
  });
}

export function fetchOpenRisk(scope: string | null, signal?: AbortSignal): Promise<OpenRisk[]> {
  return api<OpenRisk[]>("/reports/open-risk", { query: { scope }, signal });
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
