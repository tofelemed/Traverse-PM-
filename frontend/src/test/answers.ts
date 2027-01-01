import type { Asset } from "../api/assets";
import type { CaseDetail } from "../api/cases";
import type { AlertRule, AssetNode, Tag, VersionSummary } from "../api/types";

/** Complete answers of the API, for tests that are about one or two of their fields. */

/** A tag as it was just stored: no limits but those given. */
export function storedTag(given: Partial<Tag> & Pick<Tag, "id" | "source_name">): Tag {
  return {
    source: "gw-1",
    asset_id: 6,
    asset_code: "K-101",
    description: "",
    unit: "°C",
    range_lo: 0,
    range_hi: 100,
    interval_s: 60,
    alarm_lo: null,
    alarm_hi: null,
    trip_lo: null,
    trip_hi: null,
    takes_zones: false,
    zone_ab: null,
    zone_bc: null,
    zone_cd: null,
    role: null,
    ...given,
  };
}

/** What a tag form sends, as the server gives it back: the equipment by id and code. */
export function tagOf(id: number, sent: unknown): Tag {
  const { asset, confirm_unit_change, distinct_from, ...given } = sent as Record<string, unknown>;
  void [confirm_unit_change, distinct_from];
  const code = typeof asset === "string" ? { asset_code: asset } : {};
  return storedTag({ id, ...code, ...given } as Parameters<typeof storedTag>[0]);
}

export const alertRule = (
  given: Pick<AlertRule, "id" | "kind" | "tag_id" | "warning" | "alert">,
) => ({
  state: "Normal",
  persistence_n: 3,
  persistence_m: 5,
  on_delay_s: 0,
  clear_cycles: 5,
  deadband: 0.1,
  enabled: true,
  ...given,
});

/** The short form of a version, as lists and the head of a model carry it. */
export const summaryOf = ({
  id,
  version,
  status,
  algorithm,
  created_at,
  status_changed_at,
}: VersionSummary): VersionSummary => ({
  id,
  version,
  status,
  algorithm,
  created_at,
  status_changed_at,
});

const WEEK = { start: "2026-10-14T08:15:00Z", end: "2026-10-21T08:15:00Z" };

/** The scores of a model over a period in which it did not score. */
export const NO_SCORES = {
  ...WEEK,
  raw: true,
  bucket_s: null,
  source: "score",
  ts: [],
  min: {},
  max: {},
};

export const job = (id: number, type: string, status: string, given: object = {}) => ({
  id,
  type,
  status,
  progress: null,
  attempts: 1,
  result: null,
  error: null,
  created_at: "2026-10-21T08:00:00Z",
  finished_at: null,
  ...given,
});

/** No other system set up, or none that ever answered. */
export const NO_BROKER = {
  configured: false,
  connected: false,
  url: null,
  topic: null,
  last_message_at: null,
  last_error: null,
  updated_at: null,
};

/** A gateway that is registered and has sent nothing yet. */
export const quietSource = (source: string) => ({
  source,
  accepted_total: 0,
  rejected_total: 0,
  last_received_at: null,
  last_sample_ts: null,
  per_minute: 0,
  interval_s: 60,
  stale: false,
  stale_after_s: 120,
  tags: 2,
  skew_s: null,
  skewed: false,
});

/** One asset as its own page reads it. */
export const assetPage = (asset: Asset, health: Partial<AssetNode> = {}) => ({
  ...asset,
  ancestors: [],
  health: {
    id: asset.id,
    code: asset.code,
    name: asset.name,
    level: asset.level,
    criticality: asset.criticality,
    asset_type: asset.asset_type,
    open_alerts: 0,
    band: null,
    health: null,
    counts: {},
    worst: null,
    models: [],
    children: [],
    ...health,
  },
});

/** A case that waits for its closing. */
export const CASE: CaseDetail = {
  id: 6,
  number: "C-0006",
  title: "High bearing temperature",
  asset_id: 6,
  asset_code: "K-101",
  asset_path: "Site A / Ammonia unit / K-101",
  status: "Monitoring",
  priority: "P2",
  priority_set: false,
  assignee_id: null,
  assignee: null,
  due: null,
  work_order: null,
  overdue: false,
  outcome: null,
  review_requested: false,
  alert_ids: [31],
  created_at: "2026-10-20T08:00:00Z",
  updated_at: "2026-10-20T08:00:00Z",
  closed_at: null,
  lead_days: null,
  limit_at: null,
  act_by: null,
  confirmed_mode_id: null,
  mode_other: null,
  avoided: false,
  baseline_changed: false,
  value_estimate: null,
  value_basis: null,
  lessons: null,
  dcs_alarm_at: null,
  functional_failure_at: null,
  cancel_reason: null,
  created_by: 1,
  snapshot: { taken_at: "2026-10-20T08:00:00Z", alerts: [], models: [] },
  activities: [],
  actions: [],
  attachments: [],
};
