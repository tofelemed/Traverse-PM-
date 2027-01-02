import type { Page, Route } from "@playwright/test";

import type { AdminUser, ApiKey, Retention, RuleSet, SensorHealth } from "../src/api/admin";
import type { Coverage as ModeCoverage, FailureMode } from "../src/api/diagnostics";
import type { IngestionHealth, Reject } from "../src/api/ingestion";
import type { Delivery } from "../src/api/notifications";
import type { AssetType, CatalogueRole, Coverage } from "../src/api/registry";
import type { AuditEntry, Tag } from "../src/api/types";
import { NO_BROKER } from "../src/test/answers";
import { json } from "./answer";

const AT = "2026-10-20T08:00:00Z";
/** As the server's RuleParams. */
const DQ_DEFAULTS = {
  stale: true,
  stale_factor: 3,
  out_of_range: true,
  flatline: true,
  flatline_window: 30,
  flatline_std_pct: 0.1,
  flatline_guard_pct: 1,
  flatline_used: false,
  spike: true,
  spike_pct: 25,
  uncertain_quality: true,
};
const ROLE = {
  code: "de_bearing_temp",
  name: "Drive-end bearing temperature",
  unit: "°C",
  quantity: "temperature",
};

/**
 * Something to show on the pages that mockApi leaves empty: one or two records of each
 * kind, on top of mockApi, for tests that look at every page (axe-core).
 */
export async function mockContent(page: Page, asset: { id: number; code: string }) {
  const tag: Tag = {
    id: 1,
    source: "gw-1",
    source_name: "P101.TI1.PV",
    asset_id: asset.id,
    asset_code: asset.code,
    description: "Bearing temperature, drive end",
    unit: "°C",
    range_lo: 0,
    range_hi: 150,
    interval_s: 60,
    alarm_lo: null,
    alarm_hi: 95,
    trip_lo: null,
    trip_hi: null,
    takes_zones: false,
    zone_ab: null,
    zone_bc: null,
    zone_cd: null,
    role: ROLE.code,
    has_history: true,
  };
  const type: AssetType = {
    id: 1,
    code: "pump",
    name: "Centrifugal pump",
    description: "",
    iso_class: "PU",
    retired: false,
    roles: [ROLE],
  };
  const role: CatalogueRole = { ...ROLE, description: "", retired: false, types: ["pump"] };
  const users: AdminUser[] = [
    {
      id: 1,
      username: "ana",
      display_name: "Ana Analyst",
      email: "ana@plant.example",
      active: true,
      roles: [{ role: "analyst", scope_asset_id: null }],
      locked_until: null,
      last_login_at: AT,
    },
    {
      id: 2,
      username: "vic",
      display_name: "Vic Viewer",
      email: null,
      active: false,
      roles: [{ role: "viewer", scope_asset_id: asset.id }],
      locked_until: null,
      last_login_at: null,
    },
  ];
  const sensor: SensorHealth = {
    tag_id: tag.id,
    source: tag.source,
    source_name: tag.source_name,
    asset_code: asset.code,
    status: "Failure",
    rule: "flatline",
    effect: "The sensor is left out of the model",
    since: AT,
    evaluated_at: AT,
    models: [`${asset.code} / main`],
    exclusion: null,
  };
  const mode: FailureMode = {
    id: 26,
    asset_type: "pump",
    code: "seal_leak",
    version: 1,
    name: "Seal leak",
    iso_code: "ELP",
    description: "",
    symptoms: [{ role: ROLE.code, direction: "up", weight: 1, need: "usual" }],
    tasks: [
      {
        description: "Inspect the mechanical seal",
        by: "Maintenance",
        needs: "Stopped",
        parts: null,
        hours: null,
      },
    ],
    comment: "",
    updated_at: AT,
    updated_by: null,
    retired_at: null,
  };
  const rules: RuleSet = {
    scope: "",
    version: 1,
    overrides: { stale_factor: 5 },
    comment: "Slow analysers",
    created_at: AT,
    defaults: DQ_DEFAULTS,
  };
  const health: IngestionHealth = {
    checked_at: AT,
    sources: [
      {
        source: "gw-1",
        last_received_at: AT,
        last_sample_ts: AT,
        accepted_total: 120_000,
        rejected_total: 3,
        per_minute: 42,
        interval_s: 60,
        tags: 1,
        stale: true,
        stale_after_s: 120,
        skew_s: 0,
        skewed: false,
      },
    ],
    tags: [
      {
        tag_id: tag.id,
        source: tag.source,
        source_name: tag.source_name,
        asset_code: asset.code,
        interval_s: 60,
        last_sample_ts: AT,
        stale: true,
      },
    ],
    broker: {
      configured: true,
      url: "mqtts://broker.plant.example:8883",
      tls: true,
      topic: "pmp/#",
      connected: false,
      last_message_at: AT,
      last_error: "Connection refused",
      updated_at: AT,
    },
    results: NO_BROKER,
    topic_prefix: "pmp",
    accepted_24h: 60_480,
    rejected_24h: 3,
  };
  const reject: Reject = {
    received_at: AT,
    source: "gw-1",
    transport: "mqtt",
    tag: "P101.XX.PV",
    sample_ts: AT,
    value: 4.2,
    reason: "unmapped_tag",
    detail: null,
  };
  const coverage: Coverage = {
    tag_id: tag.id,
    first_ts: "2026-06-01T00:00:00Z",
    last_ts: AT,
    samples: 200_000,
    gaps: 2,
  };
  const delivery: Delivery = {
    id: 1,
    user_id: 1,
    event: "alert_raised",
    alert_id: 1,
    case_id: null,
    recipient: "ana@plant.example",
    subject: "P1 alert",
    status: "failed",
    attempts: 3,
    next_attempt_at: AT,
    last_error: "Connection refused",
    summary_id: null,
    created_at: AT,
    sent_at: null,
  };
  const audit: AuditEntry = {
    id: 1,
    ts: AT,
    user_id: 1,
    actor_type: "user",
    entity: "tag",
    entity_id: "1",
    name: "TI-1011",
    action: "update",
    before: { alarm_hi: 90 },
    after: { alarm_hi: 95 },
    ip: "192.0.2.10",
  };
  const retention: Retention = {
    raw_months: 24,
    aggregate_months: 60,
    last_run_at: AT,
    last_result: "done",
    last_removed: 1200,
    next_run_at: "2026-10-21T02:00:00Z",
    database_bytes: 5e9,
    raw_samples: 2e8,
    items: [
      {
        kind: "raw",
        label: "Raw samples",
        days: 730,
        min_days: 365,
        unit: "days",
        note: "",
        size_bytes: 4e9,
      },
    ],
  };
  const key: ApiKey = {
    id: 1,
    prefix: "a1b2c3",
    name: "Site A gateway",
    scope: "ingest",
    created_at: AT,
    revoked_at: null,
    last_used_at: AT,
    sources: ["gw-1"],
  };
  const coverageOfModes: ModeCoverage = {
    asset_type: "centrifugal_pump",
    modes: [
      {
        mode_id: 26,
        name: mode.name,
        detection: "possible",
        measured: 0.4,
        not_measured: [{ role: "seal_leakage", name: "Seal leakage", source_name: null }],
        extras: [],
        same_as: ["Bearing wear"],
      },
    ],
  };
  const list = (items: unknown[]) => ({ items, next_cursor: null });
  const answers: Record<string, unknown> = {
    "/tags": list([tag]),
    "/tags/coverage": [coverage],
    "/asset-types": [type],
    "/roles": [role],
    "/library": [mode],
    "/library/coverage": coverageOfModes,
    "/library/26/versions": [mode],
    "/versions/1/shadow": null, // not scored in shadow
    "/users": users,
    "/sensors/health": list([sensor]),
    "/dq/rules": rules,
    "/ingest/health": health,
    "/ingest/rejects": [reject],
    "/notifications/log": [delivery],
    "/audit": list([audit]),
    "/audit/entities": ["tag"],
    "/retention": retention,
    "/api-keys": [key],
    "/gateway-sources": [{ code: "gw-1", name: "Plant OPC", description: "", tags: 1 }],
  };
  await page.route("**/api/v1/**", (route: Route) => {
    const path = new URL(route.request().url()).pathname.replace("/api/v1", "");
    if (route.request().method() !== "GET" || !(path in answers)) return route.fallback();
    return json(route, answers[path]);
  });
}
