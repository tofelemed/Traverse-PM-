import { api } from "./client";
import type {
  AlertRulesIn,
  AuditEntry,
  Job,
  LatestCycle,
  ModelDefinitionIn,
  ModelDetail,
  ModelSummary,
  SensorTrend,
  StartCurve,
  Starts,
  StatusPeriod,
  TrainingData,
  Trend,
  VersionSummary,
} from "./types";

/** Every model, or those of one equipment. */
export function fetchModels(signal?: AbortSignal, asset?: string): Promise<ModelSummary[]> {
  return api<ModelSummary[]>("/models", { query: { asset }, signal });
}

export interface ModelTrend extends Trend {
  model_id: number;
  alert_limit: number | null; // of the Deviation Index
}

/** The DI and Health trend of every model in service at or below an asset, in one request. */
export function fetchScoresBelow(
  asset: string,
  from: Date,
  to: Date,
  px: number,
  signal?: AbortSignal,
): Promise<ModelTrend[]> {
  return api<ModelTrend[]>("/models/scores", {
    query: { under: asset, from: from.toISOString(), to: to.toISOString(), px },
    signal,
  });
}

/** DI and Health over a period, downsampled to about `px` points (min and max per bucket). */
export function fetchScores(
  modelId: number,
  from: Date,
  to: Date,
  px: number,
  signal?: AbortSignal,
  version?: number | null,
): Promise<Trend> {
  return api<Trend>(`/models/${modelId}/scores`, {
    query: { from: from.toISOString(), to: to.toISOString(), px, version },
    signal,
  });
}

export function fetchModel(id: number, signal?: AbortSignal): Promise<ModelDetail> {
  return api<ModelDetail>(`/models/${id}`, { signal });
}

/** Every sensor at the latest cycle of the version in service (or of `version`). */
export function fetchLatest(
  id: number,
  version: number | null,
  signal?: AbortSignal,
  at: string | null = null,
): Promise<LatestCycle> {
  return api<LatestCycle>(`/models/${id}/latest`, { query: { version, at }, signal });
}

/** The starts to compare; empty lists when the version in service has no start-up range. */
export function fetchStarts(id: number, signal?: AbortSignal): Promise<Starts> {
  return api<Starts>(`/models/${id}/starts`, { signal });
}

export function fetchStartCurve(
  id: number,
  at: string,
  tagId: number,
  signal?: AbortSignal,
): Promise<StartCurve> {
  return api<StartCurve>(`/models/${id}/starts/curve`, { query: { at, tag_id: tagId }, signal });
}

export function fetchStatusPeriods(
  id: number,
  from: Date,
  to: Date,
  version: number | null,
  signal?: AbortSignal,
): Promise<StatusPeriod[]> {
  return api<StatusPeriod[]>(`/models/${id}/status-periods`, {
    query: { from: from.toISOString(), to: to.toISOString(), version },
    signal,
  });
}

/** Actual, predicted, residual, q and z of some sensors (by source name). */
export function fetchOutputs(
  id: number,
  tags: readonly string[],
  from: Date,
  to: Date,
  px: number,
  version: number | null,
  signal?: AbortSignal,
): Promise<SensorTrend[]> {
  return api<SensorTrend[]>(`/models/${id}/outputs`, {
    query: { tags: tags.join(","), from: from.toISOString(), to: to.toISOString(), px, version },
    signal,
  });
}

export type LifecycleAction = "deploy" | "pause" | "resume" | "retire" | "reject";

/** Change a version's status (ARC Figure 7); the server checks what is allowed. */
export function changeVersion(versionId: number, action: LifecycleAction): Promise<ModelDetail> {
  return api<ModelDetail>(`/versions/${versionId}/${action}`, { method: "POST" });
}

/** Ask a second engineer to approve deploying a Validated version with these limits, or to
 * approve these limits for the version in service. */
export function requestApproval(
  versionId: number,
  rules: AlertRulesIn,
  note: string,
): Promise<ModelDetail> {
  return api<ModelDetail>(`/versions/${versionId}/approval-request`, {
    method: "POST",
    body: { rules, note },
  });
}

/** Take back or decline a request that is not approved yet. */
export function withdrawApproval(versionId: number): Promise<ModelDetail> {
  return api<ModelDetail>(`/versions/${versionId}/approval-request`, { method: "DELETE" });
}

/** How a version did in shadow: scored beside the version in service, without alerts. */
export interface ShadowReport {
  start: string;
  end: string;
  cycles: number;
  running: number;
  days: number; // of scored cycles
  recommended_days: number;
  enough: boolean;
  alerts: FalseAlerts; // what the limits asked for, or the model's, would have raised
  in_service_alerts: number;
}

/** Null before the version's first shadow score. */
export function fetchShadow(versionId: number, signal?: AbortSignal): Promise<ShadowReport | null> {
  return api<ShadowReport | null>(`/versions/${versionId}/shadow`, { signal });
}

/** What one set of limits found: totals over all compared models. */
export interface ComparisonReading {
  found: number;
  median_lead_h: number | null;
  false_per_model_week: number;
  lead_h: (number | null)[]; // before each of `faults`; null: missed
}

export interface ComparedAlgorithm {
  algorithm: string;
  label: string; // with the parameters that were changed
  nrmse: number | null;
  di_only: ComparisonReading;
  with_sensor_rules: ComparisonReading;
  equal_false: ComparisonReading | null; // null: the target is not met at any limit
}

/** A run of `pmp compare` that covered the model. */
export interface AlgorithmComparison {
  id: number;
  created_at: string;
  start: string;
  end: string;
  models: number;
  fault_count: number; // on all compared models
  target_false_per_model_week: number;
  faults: string[]; // on this model's equipment
  candidates: ComparedAlgorithm[];
}

/** Newest first. */
export function fetchComparisons(
  modelId: number,
  signal?: AbortSignal,
): Promise<AlgorithmComparison[]> {
  return api<AlgorithmComparison[]>(`/models/${modelId}/comparisons`, { signal });
}

/** Approve the request made at `requestedAt`: the one that was read. */
export function approveVersion(
  versionId: number,
  requestedAt: string,
  note: string,
): Promise<ModelDetail> {
  return api<ModelDetail>(`/versions/${versionId}/approval`, {
    method: "POST",
    body: { requested_at: requestedAt, note },
  });
}

/** The audit trail of one entity (administrators only: others get 403). */
export function fetchAudit(
  entity: string,
  entityId: string | number,
  signal?: AbortSignal,
): Promise<{ items: AuditEntry[] }> {
  return api<{ items: AuditEntry[] }>("/audit", {
    query: { entity, entity_id: String(entityId), limit: 100 },
    signal,
  });
}

/** Save the definition: creates the model, updates its Draft or starts a new Draft version. */
export function saveModel(definition: ModelDefinitionIn): Promise<ModelDetail> {
  return api<ModelDetail>("/models", { method: "POST", body: definition });
}

export function saveAlertRules(modelId: number, rules: AlertRulesIn): Promise<ModelDetail> {
  return api<ModelDetail>(`/models/${modelId}/alert-rules`, { method: "PUT", body: rules });
}

/** Train the model's Draft version; the worker runs the job. */
export function startTraining(
  modelId: number,
  confirmHealthy: boolean,
): Promise<{ version: VersionSummary; job_id: number | null }> {
  return api(`/models/${modelId}/versions`, {
    method: "POST",
    body: { confirm_healthy: confirmHealthy },
  });
}

/** The cleansing rules applied to the training periods, without saving anything. */
export function previewTrainingData(
  definition: ModelDefinitionIn,
  px: number,
  signal?: AbortSignal,
): Promise<TrainingData> {
  return api<TrainingData>("/models/training-data", {
    method: "POST",
    body: definition,
    query: { px },
    signal,
  });
}

export function fetchJob(id: number, signal?: AbortSignal): Promise<Job> {
  return api<Job>(`/jobs/${id}`, { signal });
}

/** Re-score a past period of a version as a background job (FR-RUN-05): scores and
 * sensor outputs are replaced; alerts, e-mails and the live status are not touched. */
export function rescoreVersion(
  versionId: number,
  start: Date,
  end: Date,
): Promise<{ job_id: number }> {
  return api(`/versions/${versionId}/rescore`, {
    method: "POST",
    body: { start: start.toISOString(), end: end.toISOString() },
  });
}

/** A request to review a model's alert limits or retrain it (UC-13 2a, UC-09 3a). */
export type ReviewAction = "limits" | "retrain" | "dq_rules" | "library";

/** A review request (PHI-001 §13.2): on a model, or on a sensor for its data-quality rules. */
export interface ModelReview {
  id: number;
  model_id: number | null;
  tag_id: number | null;
  asset_code: string;
  model_name: string | null;
  tag: string | null;
  action: ReviewAction;
  source: "case" | "alert" | "user" | "drift" | "maintenance";
  case_id: number | null;
  alert_id: number | null;
  reason: string;
  requested_at: string;
  requested_by: string | null;
  resolved_at: string | null;
  resolved_by: string | null;
  resolution: string | null;
}

/** A model's requests, or (modelId null, sensors true) every sensor request. */
export function fetchReviews(
  modelId: number | null,
  open: boolean,
  signal?: AbortSignal,
  sensors = false,
): Promise<ModelReview[]> {
  return api<ModelReview[]>("/model-reviews", {
    query: { model_id: modelId, open, sensors: sensors || null },
    signal,
  });
}

export function requestReview(
  modelId: number,
  reason: string,
  action: "limits" | "retrain" = "limits",
): Promise<ModelReview> {
  return api<ModelReview>(`/models/${modelId}/reviews`, {
    method: "POST",
    body: { reason, action },
  });
}

export function resolveReview(reviewId: number, resolution: string): Promise<ModelReview> {
  return api<ModelReview>(`/model-reviews/${reviewId}/resolve`, {
    method: "POST",
    body: { resolution },
  });
}

/** What one rule raised on the version's hold-out (normal operation: every alert is false). */
export interface RuleFalseAlerts {
  kind: "di" | "sensor";
  tag_id: number | null;
  source_name: string | null;
  warning: number;
  alerts: number;
  per_week: number;
}

/** PHI-001 §7.6: the one false-alert estimate behind the limits screen and the deploy check. */
export interface FalseAlerts {
  per_week: number;
  allowed_per_week: number;
  accepted: boolean;
  holdout_days: number;
  uncertain: boolean;
  /** False for a version trained before the hold-out was kept: only the total is known. */
  per_rule: boolean;
  rules: RuleFalseAlerts[];
}

export interface SuggestedLimits {
  rules: AlertRulesIn;
  before: FalseAlerts;
  after: FalseAlerts;
  met: boolean;
}

export function estimateFalseAlerts(
  versionId: number,
  rules: AlertRulesIn,
  signal?: AbortSignal,
): Promise<FalseAlerts> {
  return api<FalseAlerts>(`/versions/${versionId}/false-alerts`, {
    method: "POST",
    body: rules,
    signal,
  });
}

/** The noisiest rules' warning limits raised just enough for at most one a week. */
export function suggestLimits(versionId: number, rules: AlertRulesIn): Promise<SuggestedLimits> {
  return api<SuggestedLimits>(`/versions/${versionId}/suggested-limits`, {
    method: "POST",
    body: rules,
  });
}
