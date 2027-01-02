import { type Page, fetchAllPages } from "./assets";
import type { WorkDetails } from "./diagnostics";
import type { Urgency } from "./forecasts";
import { api } from "./client";

export type CaseStatus =
  "Open" | "Investigating" | "Action required" | "Monitoring" | "Closed" | "Cancelled";
export type Outcome = "true_finding" | "false_alert" | "sensor_issue" | "known_condition";

/** A case in the list (SCR-09). */
export interface CaseSummary {
  id: number;
  number: string; // C-nnnn
  title: string;
  status: CaseStatus;
  priority: string;
  asset_id: number;
  asset_code: string;
  asset_path: string;
  assignee_id: number | null;
  assignee: string | null;
  due: string | null; // YYYY-MM-DD
  work_order?: string | null;
  overdue: boolean;
  outcome: Outcome | null;
  review_requested: boolean;
  alert_ids: number[];
  created_at: string;
  updated_at: string;
  closed_at: string | null;
  lead_days?: number | null; // days for parts and crew
  act_by?: string | null; // YYYY-MM-DD: the latest day to start, for a limit ahead
  limit_at?: string | null;
}

export interface CaseActivity {
  id: number;
  ts: string;
  type:
    | "created"
    | "comment"
    | "attachment"
    | "action"
    | "state_change"
    | "assignment"
    | "update"
    | "link"
    | "closure";
  author_id: number | null;
  author: string | null;
  body: string;
  data: Record<string, unknown>;
  attachment_id: number | null;
}

export interface CaseAction extends WorkDetails {
  id: number;
  description: string;
  owner_id: number | null;
  owner: string | null;
  due: string | null;
  status: "open" | "done";
  created_at: string;
  done_at: string | null;
}

export interface CaseAttachment {
  id: number;
  filename: string;
  content_type: string;
  size: number;
  sha256: string;
  created_at: string;
  created_by: number | null;
}

/** What was known when the case was created (immutable, FR-CAS-01). */
export interface CaseSnapshot {
  taken_at: string;
  alerts: {
    id: number;
    model_id: number;
    kind: "di" | "sensor";
    tag: string | null;
    state: string;
    severity: string;
    limit?: string; // "Zone D, above 7.1 mm/s" when not the model raised it
    priority: string | null;
    raised_at: string;
  }[];
  models: {
    model_id: number;
    model: string;
    asset_code: string;
    version: number;
    /** The cycle the evidence comes from: the last one with data before the case. */
    at: string | null;
    /** Share of the alert's cycles outside the training envelope; null: no envelope. */
    outside_envelope?: number | null;
    limits: { warning: number; alert: number } | null;
    trend?: { ts: string[]; di: (number | null)[]; health: (number | null)[] };
    sensors?: {
      tag_id: number;
      source_name: string | null;
      actual: number | null;
      predicted: number | null;
      z: number | null;
      contribution: number | null;
      dq_status: string;
      dq_rule: string | null;
      used: boolean | null;
    }[];
    diagnosis?: {
      mode_id?: number; // snapshots from plan 9.4 on
      code: string;
      name: string;
      version: number;
      score: number | null;
      insufficient_evidence: boolean;
      supported?: boolean; // not in snapshots taken before 1 January 2027
    }[];
    forecast: {
      id: number;
      target: string;
      tag: string | null;
      threshold: number;
      urgency: Urgency;
      median_h: number | null;
      lower_h: number | null;
      upper_h: number | null;
      valid: boolean;
      at: string;
    } | null;
  }[];
}

export interface CaseDetail extends CaseSummary {
  priority_set: boolean;
  confirmed_mode_id: number | null;
  /** A failure mode the library does not have, in words. */
  mode_other?: string | null;
  avoided?: boolean;
  /** A part was replaced or the machine realigned: the model is to be retrained. */
  baseline_changed?: boolean;
  value_estimate: number | null;
  value_basis?: string | null;
  lessons: string | null;
  dcs_alarm_at: string | null;
  functional_failure_at: string | null;
  cancel_reason: string | null;
  created_by: number | null;
  snapshot: CaseSnapshot;
  /** Each linked alert's state now, by alert ID; the snapshot keeps the state at creation. */
  alert_states?: Record<string, string>;
  activities: CaseActivity[];
  actions: CaseAction[];
  attachments: CaseAttachment[];
}

export interface CasePerson {
  id: number;
  username: string;
  display_name: string;
  roles: string[];
}

export interface CaseFilter {
  status?: CaseStatus | null;
  open_only?: boolean;
  priority?: string | null;
  mine?: boolean;
  overdue?: boolean;
  outcome?: Outcome | null;
  asset?: string | null; // code: cases at or below it
  q?: string | null;
}

export interface CaseTotals {
  total: number;
  open: number;
  action_required: number;
  overdue: number;
  closed_30d: number;
}

/** One page of the case list: open cases first, then priority, due date and newest. */
export function fetchCases(
  filter: CaseFilter,
  signal?: AbortSignal,
  cursor: string | null = null,
  limit = 100,
): Promise<Page<CaseSummary> & { total: number }> {
  return api<Page<CaseSummary> & { total: number }>("/cases", {
    query: {
      status: filter.status || null,
      open_only: filter.open_only || null,
      priority: filter.priority || null,
      mine: filter.mine || null,
      overdue: filter.overdue || null,
      outcome: filter.outcome || null,
      asset: filter.asset || null,
      q: filter.q || null,
      cursor,
      limit,
    },
    signal,
  });
}

/** Every case matching the filter. */
export function fetchAllCases(
  filter: Pick<CaseFilter, "open_only" | "asset">,
  signal?: AbortSignal,
): Promise<CaseSummary[]> {
  return fetchAllPages<CaseSummary>("/cases", signal, {
    open_only: filter.open_only || null,
    asset: filter.asset || null,
  });
}

/** How many cases there are, in the whole plant or at and below `asset`. */
export function fetchCaseTotals(asset: string | null, signal?: AbortSignal): Promise<CaseTotals> {
  return api<CaseTotals>("/cases/totals", { query: { asset }, signal });
}

export function fetchCase(id: number, signal?: AbortSignal): Promise<CaseDetail> {
  return api<CaseDetail>(`/cases/${id}`, { signal });
}

export function fetchCasePeople(id: number, signal?: AbortSignal): Promise<CasePerson[]> {
  return api<CasePerson[]>(`/cases/${id}/people`, { signal });
}

export interface CaseIn {
  alert_ids: number[];
  title: string | null;
  priority?: string;
  assignee_id?: number | null;
  due?: string | null;
  /** Add this failure mode's recommended tasks as actions. */
  mode_id?: number | null;
}

export function createCase(body: CaseIn): Promise<CaseDetail> {
  return api<CaseDetail>("/cases", { method: "POST", body });
}

export interface CasePatch {
  title?: string;
  priority?: string;
  assignee_id?: number | null;
  due?: string | null;
  work_order?: string | null;
  /** What the changed fields held when the person began: refused if it is no longer so. */
  seen?: Omit<CasePatch, "title" | "seen">;
}

export function updateCase(id: number, patch: CasePatch): Promise<CaseDetail> {
  return api<CaseDetail>(`/cases/${id}`, { method: "PATCH", body: patch });
}

export function transitionCase(
  id: number,
  status: Exclude<CaseStatus, "Open" | "Closed">,
  reason: string | null = null,
): Promise<CaseDetail> {
  return api<CaseDetail>(`/cases/${id}/transition`, {
    method: "POST",
    body: { status, reason },
  });
}

export function addComment(id: number, body: string): Promise<CaseDetail> {
  return api<CaseDetail>(`/cases/${id}/activities`, {
    method: "POST",
    body: { type: "comment", body },
  });
}

export function addAction(
  id: number,
  description: string,
  ownerId: number | null,
  due: string | null,
): Promise<CaseDetail> {
  return api<CaseDetail>(`/cases/${id}/activities`, {
    method: "POST",
    body: { type: "action", body: description, owner_id: ownerId, due },
  });
}

/** FR-ADV-01: a failure mode's recommended tasks become actions (once each). */
export function addModeTasks(id: number, modeId: number): Promise<CaseDetail> {
  return api<CaseDetail>(`/cases/${id}/tasks`, { method: "POST", body: { mode_id: modeId } });
}

export function completeAction(id: number, actionId: number): Promise<CaseDetail> {
  return api<CaseDetail>(`/cases/${id}/actions/${actionId}/done`, { method: "POST" });
}

/** Take back that an action is done. */
export function reopenAction(id: number, actionId: number): Promise<CaseDetail> {
  return api<CaseDetail>(`/cases/${id}/actions/${actionId}/reopen`, { method: "POST" });
}

/** One line of the action plan: an action with its case, equipment and time to limit. */
/** A closed case that found the same failure mode. */
export interface SimilarCase {
  id: number;
  number: string;
  asset_id: number;
  asset_code: string;
  closed_at: string;
  found: string;
  lessons: string | null;
}

/** By a case's failure mode, or by the likely cause of the equipment's active alerts: this
 * equipment first, then others of its type, the latest first. */
export function fetchSimilarCases(
  of: { case_id: number } | { asset_id: number },
  signal?: AbortSignal,
): Promise<SimilarCase[]> {
  return api<SimilarCase[]>("/cases/similar", { query: of, signal });
}

export interface PlannedAction extends CaseAction {
  overdue: boolean;
  /** The action has no date of its own: `due` is the case's. */
  due_of_case: boolean;
  case_id: number;
  case_number: string;
  case_title: string;
  priority: string;
  work_order: string | null;
  assignee_id: number | null;
  asset_id: number;
  asset_code: string;
  asset_name: string;
  unit_id: number | null;
  unit: string | null;
  forecast_urgency: string | null;
  forecast_lower_h: number | null; // from now
  forecast_upper_h: number | null;
  forecast_at: string | null; // its own time
  lead_days?: number | null;
  act_by?: string | null; // the latest day to start, of its case
  limit_at?: string | null;
}

export function fetchActions(
  status: "open" | "done" | "all",
  mine: boolean,
  signal?: AbortSignal,
): Promise<PlannedAction[]> {
  return api<PlannedAction[]>("/actions", { query: { status, mine: mine || null }, signal });
}

export function planAction(
  id: number,
  actionId: number,
  plan: Partial<WorkDetails> & { owner_id?: number | null; due?: string | null },
): Promise<CaseDetail> {
  return api<CaseDetail>(`/cases/${id}/actions/${actionId}`, { method: "PATCH", body: plan });
}

export function addAttachment(id: number, file: File, comment: string): Promise<CaseDetail> {
  const form = new FormData();
  form.append("file", file);
  form.append("comment", comment);
  return api<CaseDetail>(`/cases/${id}/attachments`, { method: "POST", body: form });
}

export function attachmentUrl(caseId: number, attachmentId: number): string {
  return `/api/v1/cases/${caseId}/attachments/${attachmentId}`;
}

export interface Closure {
  outcome: Outcome;
  confirmed_mode_id: number | null;
  mode_other?: string | null;
  avoided?: boolean;
  baseline_changed?: boolean;
  value_estimate: number | null;
  value_basis?: string | null;
  lessons: string | null;
  /** A sensor issue: the sensors whose data-quality rules to tune. */
  sensor_ids?: number[];
  /** A true finding: when the DCS alarm and the functional failure came, if they did. Either
   * may be before the alert, which then came late. */
  dcs_alarm_at?: string | null;
  functional_failure_at?: string | null;
}

export function closeCase(id: number, closure: Closure): Promise<CaseDetail> {
  return api<CaseDetail>(`/cases/${id}/close`, { method: "POST", body: closure });
}

/** A case for a failure that no alert announced. */
export function reportFailure(
  asset: string,
  failedAt: string,
  title: string | null,
): Promise<CaseDetail> {
  return api<CaseDetail>("/cases/failures", {
    method: "POST",
    body: { asset, failed_at: failedAt, title },
  });
}

export interface ModelEffect {
  model_id: number;
  model: string;
  /** Median Deviation Index of the last 24 running hours before the first action was done. */
  before: number | null;
  /** The same of the last 24 running hours since the last action was done. */
  after: number | null;
  running_h: number;
}

/** The deviation before and after the work of a case. */
export interface WorkEffect {
  first_done: string | null;
  last_done: string | null;
  until: string;
  models: ModelEffect[];
  /** The case's alerts that are still active. */
  active_alerts: number[];
  watch_h: number;
}

export function fetchWorkEffect(id: number, signal?: AbortSignal): Promise<WorkEffect> {
  return api<WorkEffect>(`/cases/${id}/effect`, { signal });
}

/** Who a new case on this asset can be assigned to. */
export function fetchAssetPeople(assetId: number, signal?: AbortSignal): Promise<CasePerson[]> {
  return api<CasePerson[]>(`/assets/${assetId}/people`, { signal });
}
