/** Shapes of the REST API's answers (OpenAPI document at /api/v1/openapi.json). */

import type { Band } from "../components/status";

export interface ModelHealth {
  model_id: number;
  name: string;
  band: Band;
  health: number | null;
  status: string | null;
  reason: string | null;
  last_cycle: string | null;
  since?: string | null; // when this status began
  settling_until?: string | null; // while the machine settles after a start
}

export type Consequence = "High" | "Medium" | "Low";

/** What a failure of the equipment would do; null: not answered. */
export interface ConsequenceAnswers {
  safety: Consequence | null;
  environment: Consequence | null;
  production: Consequence | null;
  repair_cost: Consequence | null;
  spare_installed: boolean | null;
}

/** Why the equipment has its class. */
export interface CriticalityBasis extends ConsequenceAnswers {
  /** The class the answers lead to; null without a consequence. */
  proposed: string | null;
  /** Why the equipment has another class than proposed. */
  reason: string | null;
}

export interface AssetNode {
  id: number;
  code: string;
  name: string;
  level: string;
  criticality: string | null;
  criticality_basis: CriticalityBasis | null;
  asset_type: string | null;
  asset_type_name: string | null;
  open_alerts: number;
  band: Band | null; // null: not monitored (no model beneath)
  health: number | null;
  counts: Partial<Record<Band, number>>;
  worst: string | null;
  models: ModelHealth[];
  children: AssetNode[];
}

export interface Crumb {
  id: number;
  code: string;
  name: string;
}

export interface AssetDetail {
  id: number;
  code: string;
  name: string;
  level: string;
  parent_id: number | null;
  criticality: string | null;
  criticality_basis: CriticalityBasis | null;
  asset_type: string | null;
  description: string;
  ancestors: Crumb[];
  health: AssetNode;
}

export interface Runtime {
  status: string;
  reason: string | null;
  since: string;
  last_cycle: string | null;
  version_id: number | null;
  band: Band;
  di: number | null;
  health: number | null;
  settling_until?: string | null; // while the machine settles after a start
}

export interface VersionSummary {
  id: number;
  version: number;
  status: string;
  algorithm: string;
  created_at: string;
  status_changed_at: string | null;
}

/** Where a Validated version stands with the second engineer's approval. */
export type ApprovalState = "none" | "requested" | "approved";

/** A request that waits; `own`: the signed-in user asked, so someone else approves. */
export interface ApprovalRequest {
  at: string;
  own: boolean;
}

/** The request to deploy a version with these limits, and its approval. */
export interface VersionApproval {
  rules: AlertRulesIn;
  note: string;
  requested_by: string | null;
  requested_at: string;
  approved_by: string | null;
  approved_at: string | null;
  approval_note: string;
  cannot_approve: string | null; // why the signed-in user may not approve; null: they may
}

export interface ModelSummary {
  id: number;
  asset_code: string;
  name: string;
  description: string;
  latest: VersionSummary;
  in_service: VersionSummary | null;
  runtime: Runtime | null;
  alerts_30d: number;
  /** Open requests to review the limits or retrain (UC-13 2a, UC-09 3a). */
  open_reviews?: number;
  /** Of the latest version; null when it is not Validated or no approval is needed here. */
  approval?: ApprovalState | null;
  approval_request?: ApprovalRequest | null; // of the latest version, while it waits
  limits_requested?: boolean; // new limits for the version in service wait for approval
  limits_request?: ApprovalRequest | null;
  too_few_sensors?: boolean; // in service with fewer than 3 sensors (made before the minimum)
}

export interface AlertCondition {
  source: "model" | "zone" | "alarm" | "startup";
  severity: "Alert" | "Warning";
  text: string; // "Zone D, above 7.1 mm/s"
}

export interface Alert {
  id: number;
  model_id: number;
  model: string;
  asset_id: number;
  asset_code: string;
  kind: "di" | "sensor";
  tag_id: number | null;
  tag: string | null;
  state: string;
  severity: "Alert" | "Warning";
  priority: string | null;
  raised_at: string;
  condition_active: boolean;
  ack_at: string | null;
  shelved_until: string | null;
  shelve_reason: string | null;
  /** The equipment is in a planned outage until then: not evaluated, mailed or forecast. */
  held_until?: string | null;
  closed_at: string | null;
  cleared_at: string | null; // when the condition returned to normal
  asset_path: string; // "Site A / Ammonia unit / K-101"
  version: number | null;
  di: number | null; // the model's latest
  health: number | null;
  persistence_n: number | null; // of the rule's last m cycles, how many met the severity
  persistence_m: number | null;
  /** The newest forecast stored with the alert (FR-PRG-02), and its time. */
  forecast_id?: number | null;
  forecast_at?: string | null;
  /** As of now, as are the hours: below 0 they have gone by. */
  forecast_urgency?: "Immediate" | "High" | "Medium" | "Low" | "None" | null;
  forecast_lower_h?: number | null;
  forecast_upper_h?: number | null;
  forecast_median_h?: number | null;
  /** The earliest the limit may be reached; null: not within 30 days, or no forecast. */
  limit_at?: string | null;
  /** The open case the alert is in (8.4). */
  case_id?: number | null;
  case_number?: string | null;
  /** What the alert turned out to be, once someone said so. */
  judgement?: Judgement | null;
  /** What holds or held the alert when a fixed limit or a start did, worst first. */
  conditions?: AlertCondition[];
}

/** "outage": the equipment was being stopped, started or worked on. */
export type Judgement = "real" | "false" | "sensor_issue" | "known_condition" | "outage";

export interface AlertEvent {
  ts: string;
  action: string;
  from_state: string | null;
  to_state: string;
  severity: string;
  priority: string;
  user_id: number | null;
  user: string | null;
  comment: string | null;
}

export interface AlertDetail extends Alert {
  trace: Record<string, unknown>;
  history: AlertEvent[];
  /** The case whose outcome judges the alert; null: a person does. */
  judging_case?: string | null;
}

export interface PriorityCell {
  criticality: string;
  severity: string;
  priority: string;
}

export interface Trend {
  start: string;
  end: string;
  raw: boolean;
  bucket_s: number | null;
  source: string;
  ts: string[];
  min: Record<string, (number | null)[]>;
  max: Record<string, (number | null)[]>;
}

export interface Period {
  start: string;
  end: string;
}

export interface VersionDetail extends VersionSummary {
  sensors: { tag_id: number; source_name: string; description: string; required: boolean }[];
  params: Record<string, unknown>;
  error: string | null;
  training_periods?: Period[];
  validation_period?: Period | null;
  mode_filters?: string[];
  exclusion_periods?: Period[];
  maintenance_periods?: Period[]; // left out when it was trained
  outage_periods?: Period[]; // planned outages, left out as well
  metrics?: Record<string, unknown> | null;
  artefact_sha256?: string | null;
  approval?: VersionApproval | null;
}

export interface AuditEntry {
  id: number;
  ts: string;
  user_id: number | null;
  actor_type: string;
  entity: string;
  entity_id: string;
  name: string; // what people call the record
  action: string;
  before: Record<string, unknown> | null;
  after: Record<string, unknown> | null;
  ip: string | null;
}

export interface AlertRule {
  id: number;
  kind: "di" | "sensor";
  tag_id: number | null;
  warning: number;
  alert: number;
  state: string;
  persistence_n?: number;
  persistence_m?: number;
  on_delay_s?: number;
  deadband?: number;
  clear_cycles?: number;
  enabled?: boolean;
}

export interface ModelDetail extends ModelSummary {
  versions: VersionDetail[];
  approval_required?: boolean; // a second engineer approves a version before it is deployed
  alert_rules: AlertRule[];
}

export interface SensorNow {
  tag_id: number;
  source_name: string;
  description: string;
  unit: string;
  required: boolean;
  actual: number | null;
  predicted: number | null;
  residual: number | null;
  z: number | null;
  contribution: number | null;
  dq_status: string;
  dq_rule: string | null;
  used: boolean | null;
  sigma: number | null;
  warning: number;
  alert: number;
  alarm_lo?: number | null; // the tag's DCS alarm limits
  alarm_hi?: number | null;
  trip_lo?: number | null; // where the plant stops the equipment
  trip_hi?: number | null;
  zone_ab?: number | null; // the boundaries between the vibration zones A to D
  zone_bc?: number | null;
  zone_cd?: number | null;
  /** "C", or "B/C" when the boundary between the two is not given. */
  zone?: string | null;
}

/** A tag of the equipment with vibration zones that the model does not use. */
export type ZonedTag = Pick<
  SensorNow,
  | "tag_id"
  | "source_name"
  | "description"
  | "unit"
  | "actual"
  | "zone_ab"
  | "zone_bc"
  | "zone_cd"
  | "zone"
>;

export interface LatestCycle {
  version_id: number;
  version: number;
  ts: string | null;
  sensors: SensorNow[];
  zoned?: ZonedTag[];
}

/** The starts of the machine that a version learnt from, and those since. */
export interface Starts {
  settle_s: number;
  learnt: number; // 0: the version has no start-up range
  sensors: Pick<SensorNow, "tag_id" | "source_name" | "description" | "unit">[];
  starts: { at: string; learnt: boolean; settling: boolean }[]; // latest first
}

/** One sensor over one start, and its usual range over the earlier ones. */
export interface StartCurve {
  start: string;
  settle_s: number;
  band: {
    after_s: number;
    median: number | null;
    low: number | null;
    high: number | null;
    warn_low: number | null;
    warn_high: number | null;
  }[];
  actual: { after_s: number; value: number | null }[];
}

export interface StatusPeriod {
  start: string;
  end: string;
  status: string;
  reason: string | null;
}

export interface SensorTrend extends Trend {
  tag_id: number;
  source_name: string;
  /** Cycles the sensor was left out of scoring, with its NE 107 status then. */
  unused?: { start: string; end: string; status: string; rule: string | null }[];
}

/** A model definition as saved (POST /models) or previewed; times are ISO 8601. */
export interface ModelDefinitionIn {
  asset: string;
  name: string;
  description?: string;
  sensors: { tag: string; required: boolean }[];
  training_periods: Period[];
  validation_period: Period;
  mode_filters: string[];
  exclusion_periods?: Period[];
  algorithm?: string;
  params?: Record<string, unknown>;
  alert_rules?: AlertRulesIn;
}

export interface AlertRulesIn {
  di: { warning: number; alert: number; persistence_n?: number; persistence_m?: number };
  sensors: { tag: string; warning: number; alert: number }[];
}

/** What the cleansing rules leave of the training periods (SCR-06 step 3). */
export interface TrainingData {
  cycle_s: number;
  cycles: number;
  retained: number;
  mode_removed: number;
  quality_removed: number;
  maintenance?: Period[]; // left out before any rule
  outages?: (Period & { reason: string })[]; // planned outages, left out as well
  excluded_removed: number; // inside the periods excluded on the trend
  outlier_removed: number; // a sensor at |robust z| > 4
  multivariate_removed: number; // far from every operating cluster
  clusters: number[]; // retained cycles per operating cluster, largest first
  blocked: string | null;
  sensors: {
    source_name: string;
    description: string;
    required: boolean;
    usable_share: number;
    flagged: boolean;
  }[];
  bucket_s: number;
  buckets: string[];
  excluded: number[];
  values: Record<string, (number | null)[]>;
}

export interface Job {
  id: number;
  type: string;
  status: "queued" | "running" | "succeeded" | "failed";
  progress: number | null;
  attempts: number;
  result: Record<string, unknown> | null;
  error: string | null;
  created_at: string;
  finished_at: string | null;
}

export interface Tag {
  id: number;
  source: string;
  source_name: string;
  asset_id: number;
  asset_code: string;
  description: string;
  unit: string;
  range_lo: number;
  range_hi: number;
  interval_s: number;
  alarm_lo: number | null; // DCS alarm limits, in the tag's unit
  alarm_hi: number | null;
  trip_lo: number | null; // where the plant stops the equipment
  trip_hi: number | null;
  takes_zones: boolean; // its role measures a vibration or shaft displacement
  zone_ab: number | null; // the boundaries between the vibration zones A to D
  zone_bc: number | null;
  zone_cd: number | null;
  role: string | null;
  has_history?: boolean; // samples are stored, so the unit is fixed
  calculated?: boolean; // PMP calculates it from other tags
}
