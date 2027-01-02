import { type Page, expect } from "@playwright/test";

import { alertRule } from "../src/test/answers";
import { choicesOf, comparisonOf } from "../src/test/calculatedFake";
import { json } from "./answer";
import { loopChoices, loopsOf } from "./loopMock";
import { maintenanceOf } from "./maintenanceMock";

/** A fleet of `sites` x `units` x `perUnit` monitored assets, shaped like GET /assets?tree=true. */
export function fleet(sites = 5, units = 10, perUnit = 10) {
  let id = 1;
  const bands = ["Healthy", "Healthy", "Healthy", "Watch", "Alert", "Unknown"] as const;
  const leaves: { id: number; code: string; band: string; health: number | null }[] = [];
  const node = (code: string, name: string, level: string, children: object[], extra = {}) => ({
    id: id++,
    code,
    name,
    level,
    criticality: null,
    criticality_basis: null,
    asset_type: null,
    asset_type_name: null,
    open_alerts: 0,
    band: "Healthy",
    health: 90,
    counts: {},
    worst: null,
    models: [],
    children,
    ...extra,
  });
  const siteNodes = Array.from({ length: sites }, (_, s) =>
    node(
      `S${s}`,
      `Site ${s}`,
      "site",
      Array.from({ length: units }, (_, u) =>
        node(
          `S${s}U${u}`,
          `Unit ${s}.${u}`,
          "unit",
          Array.from({ length: perUnit }, (_, e) => {
            const band = bands[(s + u + e) % bands.length]!;
            const health = band === "Unknown" ? null : 30 + ((s * 7 + u * 3 + e) % 70);
            const leaf = node(`S${s}U${u}E${e}`, `Pump S${s}U${u}E${e}`, "equipment", [], {
              band,
              health,
              asset_type: "pump",
              asset_type_name: "Centrifugal pump",
              open_alerts: band === "Alert" ? 2 : band === "Watch" ? 1 : 0,
              counts: { [band]: 1 },
              models: [
                {
                  model_id: id,
                  name: "main",
                  band,
                  health,
                  status: band === "Unknown" ? "Insufficient data" : "Running",
                  reason: band === "Unknown" ? "Insufficient data: no samples" : null,
                  last_cycle: new Date().toISOString(),
                },
              ],
            });
            leaves.push({ id: leaf.id, code: leaf.code, band, health });
            return leaf;
          }),
          { band: "Alert", health: 30, counts: { Alert: 2, Watch: 2, Healthy: 5, Unknown: 1 } },
        ),
      ),
      { band: "Alert", health: 30, counts: { Alert: 20 } },
    ),
  );
  return {
    roots: [
      node("ENT", "Fleet", "enterprise", siteNodes, {
        band: "Alert",
        health: 30,
        counts: { Alert: 100 },
      }),
    ],
    leaves,
  };
}

const USER = {
  id: 1,
  username: "admin",
  display_name: "Administrator",
  email: null,
  roles: [{ role: "administrator", scope_asset_id: null }],
  permissions: Object.fromEntries(
    [
      "view",
      "alert_actions",
      "record_maintenance",
      "plan_outage",
      "run_forecasts",
      "manage_cases",
      "work_on_cases",
      "observe",
      "sensor_exclusion",
      "registry",
      "data_quality_rules",
      "models",
      "failure_modes",
      "administration",
      "audit_log",
      "own_subscriptions",
    ].map((permission) => [permission, "yes"]),
  ),
};

/** Answers every /api/v1 call the screens make, signed in as an administrator. */
export async function mockApi(
  page: Page,
  size: { sites?: number; units?: number; perUnit?: number } = {},
  points = 24, // per trend: 24 hourly points, or e.g. 800 for a 30-day trend (NFR-PERF-03)
) {
  const { roots, leaves } = fleet(size.sites, size.units, size.perUnit);
  const flat = leaves.map((l) => ({
    id: l.id,
    code: l.code,
    name: `Pump ${l.code}`,
    level: "equipment",
    parent_id: null,
    criticality: null,
    criticality_basis: null,
    asset_type: null,
    description: "",
  }));
  const models = leaves.map((l, i) => ({
    id: i + 1,
    asset_code: l.code,
    name: "main",
    description: "",
    open_reviews: i === 0 ? 1 : 0,
    alerts_30d: i % 4,
    latest: {
      id: i + 1,
      version: 1,
      status: "Deployed",
      algorithm: "median",
      created_at: "2026-10-01T00:00:00Z",
    },
    in_service: {
      id: i + 1,
      version: 1,
      status: "Deployed",
      algorithm: "median",
      created_at: "2026-10-01T00:00:00Z",
    },
    runtime: {
      status: l.band === "Unknown" ? "Insufficient data" : "Running",
      reason: null,
      since: "2026-10-01T00:00:00Z",
      last_cycle: new Date().toISOString(),
      version_id: i + 1,
      band: l.band,
      di: l.health === null ? null : 100 - l.health,
      health: l.health,
    },
  }));
  const alerts = leaves
    .filter((l) => l.band === "Alert")
    .slice(0, 20)
    .map((l, i) => ({
      id: i + 1,
      model_id: leaves.indexOf(l) + 1,
      model: "main",
      asset_id: l.id,
      asset_code: l.code,
      kind: "di",
      tag_id: null,
      tag: null,
      state: "Active-Unacknowledged",
      severity: "Alert",
      priority: "P1",
      raised_at: new Date(Date.now() - (i + 1) * 3_600_000).toISOString(),
      condition_active: true,
      ack_at: null,
      closed_at: null as string | null,
      cleared_at: null as string | null,
      shelved_until: null as string | null,
      shelve_reason: null as string | null,
      asset_path: `Site 0 / Unit / ${l.code}`,
      version: 1,
      di: l.health === null ? null : 100 - l.health,
      health: l.health,
      persistence_n: 5,
      persistence_m: 5,
    }));
  await page.route("**/api/v1/**", async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname.replace("/api/v1", "");
    if (path === "/auth/me") return json(route, { user: USER, csrf_token: "csrf" });
    if (path === "/events") {
      return route.fulfill({
        status: 200,
        contentType: "text/event-stream",
        body: ": connected\n\n",
      });
    }
    if (path === "/assets" && url.searchParams.get("tree") === "true") return json(route, roots);
    if (path === "/assets") return json(route, { items: flat, next_cursor: null });
    if (path === "/fleet/kpis") {
      return json(route, {
        assets_by_band: { Alert: 84, Watch: 83, Healthy: 250, Unknown: 83 },
        open_alerts: { P1: 10, P2: 40 },
        warnings: 3,
        unacknowledged_alerts: { P1: 10 },
        sensors_by_status: { Good: 4900, Failure: 12 },
        models_by_status: { Running: 417, "Insufficient data": 83 },
        stale_models: [],
        last_cycle: new Date().toISOString(),
      });
    }
    if (path === "/reports/repeated-findings") return json(route, []);
    if (path === "/outages") return json(route, []);
    if (path === "/reports/alert-quality")
      return json(route, { alerts: 0, frequent: [], returning: [], standing: [] });
    if (path === "/reports/open-risk")
      return json(route, [
        {
          asset_id: 1,
          asset_code: "P-1001",
          asset_name: "Feed pump",
          criticality: "A",
          alert_id: 1,
          priority: "P1",
          raised_at: new Date(Date.now() - 2 * 86_400_000).toISOString(),
          forecast_at: new Date().toISOString(),
          urgency: "High",
          limit_at: new Date(Date.now() + 5 * 86_400_000).toISOString(),
          case_id: null,
          case_number: null,
          other_case_id: null,
          other_case_number: null,
          lead_days: null,
          act_by: null,
          held_until: null,
        },
      ]);
    const indicators = (n: number) => ({
      start: "2026-01-01T00:00:00Z",
      end: "2026-04-01T00:00:00Z",
      scope: null,
      alerts: 4,
      warnings: 3,
      judged: 4,
      false_alerts: n,
      false_share: n / 4,
      model_weeks: 2,
      false_per_model_week: n / 2,
      false_target: 1,
      cases_closed: 2,
      true_findings: 1,
      median_lead_h: 40,
      median_first_lead_h: 64,
      detected_late: 0,
      lead_cases: 1,
      accuracy: 1,
      ranked: 1,
      median_cycle_h: 60,
      avoided: 1,
      failures_announced: 1,
      failures_late: 0,
      failures_missed: 1,
      value: 42000,
      valued: 1,
      currency: "AED",
    });
    if (path === "/plant/currency") return json(route, { currency: "AED" });
    if (path === "/reports/indicators") return json(route, indicators(1));
    if (path === "/reports/breakdown") {
      const by = url.searchParams.get("by");
      const parts = [1, 2, 3].map((n) => ({
        key: by === "month" ? `2026-0${n}` : `U-${n}`,
        label: `Unit ${n}`,
        indicators: indicators(n),
      }));
      return json(route, parts);
    }
    if (path === "/ingest/history-connections")
      return json(route, [{ name: "plant-pi", kind: "pi_web_api", source: "gw-1" }]);
    if (path === "/priority-matrix")
      return json(
        route,
        ["A", "B", "C"].flatMap((criticality) =>
          ["Alert", "Warning"].map((severity) => ({ criticality, severity, priority: "P2" })),
        ),
      );
    if (path === "/models") return json(route, models);
    if (/^\/models\/\d+\/comparisons$/.test(path)) {
      const reading = { found: 6, median_lead_h: 150, false_per_model_week: 0.7, lead_h: [150] };
      return json(route, [
        {
          id: 1,
          created_at: new Date(Date.now() - 86_400_000).toISOString(),
          start: new Date(Date.now() - 30 * 86_400_000).toISOString(),
          end: new Date(Date.now() - 2 * 86_400_000).toISOString(),
          models: 10,
          fault_count: 7,
          target_false_per_model_week: 0.5,
          faults: ["Bearing wear"],
          candidates: ["aakr", "pca", "boosted"].map((algorithm) => ({
            algorithm,
            label: algorithm,
            nrmse: 0.02,
            di_only: reading,
            with_sensor_rules: reading,
            equal_false: algorithm === "boosted" ? null : reading,
          })),
        },
      ]);
    }
    if (path === "/model-reviews") {
      const first = models[0]!;
      const open = {
        id: 1,
        model_id: first.id,
        asset_code: first.asset_code,
        model_name: first.name,
        action: "retrain",
        tag_id: null,
        tag: null,
        source: "alert",
        case_id: null,
        alert_id: 1,
        reason:
          "Alert A-1 was shelved as an operating condition the training did not cover: night turndown",
        requested_at: new Date(Date.now() - 86_400_000).toISOString(),
        requested_by: "ana",
        resolved_at: null,
        resolved_by: null,
        resolution: null,
      };
      const of = url.searchParams.get("model_id");
      return json(route, of === null || of === String(first.id) ? [open] : []);
    }
    if (
      [
        "/tags/coverage",
        "/calculated-values",
        "/asset-types",
        "/model-templates",
        "/users",
        "/import-profiles",
        "/gateway-sources",
        "/ingest/rejects",
        "/ingest/backfill",
        "/ops/alerts",
        "/library",
        "/models/scores",
        "/actions",
        "/cases/similar",
        "/notifications/subscriptions",
        "/notifications/events",
        "/units",
        "/roles",
      ].includes(path) ||
      /^\/assets\/\d+\/people$/.test(path)
    )
      return json(route, []);
    if (path === "/library/coverage") return json(route, { asset_type: null, modes: [] });
    if (path === "/cases") return json(route, { items: [], next_cursor: null, total: 0 });
    if (path === "/cases/totals")
      return json(route, { total: 0, open: 0, action_required: 0, overdue: 0, closed_30d: 0 });
    if (["/tags", "/unmapped-tags", "/sensors/health", "/audit"].includes(path))
      return json(route, { items: [], next_cursor: null });
    if (/^\/tags\/\d+\/trend$/.test(path)) return json(route, { ts: [], mean: [] });
    if (path === "/notifications/preferences")
      return json(route, {
        quiet_start: null,
        quiet_end: null,
        per_alert_minutes: 30,
        time_zone: "UTC",
        digest_hour: 7,
      });
    if (path === "/plant/time-zone") return json(route, { time_zone: "UTC" });
    if (path === "/dq/rules")
      return json(route, {
        scope: url.searchParams.get("scope") ?? "",
        version: 1,
        overrides: {},
        comment: "",
        created_at: null,
        defaults: {},
      });
    if (path === "/standard-content") return json(route, { release: "1.0.0", items: [] });
    if (path === "/forecasts" || path === "/forecasts/1") {
      const at = Date.now();
      const forecast = {
        id: 1,
        model_id: Number(url.searchParams.get("model_id")),
        version_id: 1,
        alert_id: null,
        target: "di",
        tag_id: null,
        tag: null,
        threshold_kind: "alert",
        threshold: 25,
        direction: "up",
        window_days: 7,
        at: new Date(at).toISOString(),
        fit: { method: "linear", params: { a: 15, b: 2 }, r2: 0.9 },
        points: 24,
        onset_at: null,
        reference_basis: null,
        reference_value: null,
        valid: true,
        reason: null,
        median_h: 120,
        lower_h: 100,
        upper_h: 140,
        crossing_at: new Date(at + 120 * 3_600_000).toISOString(),
        urgency: "High",
        summary: "Reaches 25 in 4.2 d\u20135.8 d (median 5.0 d) at the current trend",
        series: Array.from({ length: 24 }, (_, i) => ({
          ts: new Date(at - (23 - i) * 3_600_000).toISOString(),
          value: 15 - (23 - i) / 12,
        })),
        created_at: new Date(at).toISOString(),
        created_by: 1,
      };
      // The list leaves the plotted values out; the one that is drawn is read on its own.
      return json(route, path === "/forecasts" ? [{ ...forecast, series: [] }] : forecast);
    }
    const method = route.request().method();
    if (path === "/alerts") return json(route, { items: alerts, next_cursor: null });
    if (path === "/alerts/settings") return json(route, { max_shelve_days: 7 });
    if (path === "/priority-matrix") {
      return json(route, [
        { criticality: "A", severity: "Alert", priority: "P1" },
        { criticality: "A", severity: "Warning", priority: "P2" },
      ]);
    }
    if (method === "POST" && (path === "/alerts/ack" || path === "/alerts/shelve")) {
      const body = route.request().postDataJSON() as {
        ids: number[];
        reason?: string;
        minutes?: number;
      };
      const changed = alerts.filter((a) => body.ids.includes(a.id));
      for (const a of changed) {
        if (path === "/alerts/ack") a.state = "Active-Acknowledged";
        else {
          a.state = "Shelved";
          a.shelve_reason = body.reason ?? null;
          a.shelved_until = new Date(Date.now() + (body.minutes ?? 60) * 60_000).toISOString();
        }
      }
      return json(route, changed);
    }
    const alertMatch = /^\/alerts\/(\d+)$/.exec(path);
    if (alertMatch) {
      const a = alerts.find((x) => x.id === Number(alertMatch[1]));
      if (!a) return json(route, { title: "Not found", status: 404 }, 404);
      return json(route, {
        ...a,
        trace: {
          cycle: a.raised_at,
          value: 30,
          di: 30,
          health: 40,
          rule: { kind: "di", warning: 15, alert: 25 },
          inputs: {},
        },
        history: [],
      });
    }
    const compared = /^\/assets\/(\d+)\/comparison$/.exec(path);
    if (compared) {
      const ids = [Number(compared[1]), ...url.searchParams.getAll("with").map(Number)];
      return json(
        route,
        comparisonOf(
          ids.flatMap((id) => flat.filter((a) => a.id === id)),
          Date.now(),
          url.searchParams.get("role"),
        ),
      );
    }
    if (path === "/calculated-values/choices")
      return json(route, choicesOf(url.searchParams.get("asset")!));
    if (/^\/assets\/\d+\/maintenance$/.test(path)) return json(route, maintenanceOf(Date.now()));
    const loopsMatch = /^\/assets\/(\d+)\/loops(\/choices)?$/.exec(path);
    if (loopsMatch) return json(route, loopsMatch[2] ? loopChoices : loopsOf(Date.now()));
    const assetMatch = /^\/assets\/(\d+)$/.exec(path);
    if (assetMatch) {
      const leaf = leaves.find((l) => l.id === Number(assetMatch[1]));
      const node = findNode(roots, Number(assetMatch[1]));
      if (!leaf && !node) return json(route, { title: "Not found", status: 404 }, 404);
      return json(route, {
        id: node!.id,
        code: node!.code,
        name: node!.name,
        level: node!.level,
        parent_id: null,
        criticality: null,
        criticality_basis: null,
        asset_type: leaf ? "pump" : null,
        description: "",
        ancestors: [],
        health: node,
      });
    }
    const modelMatch = /^\/models\/(\d+)(\/[a-z-]+(?:\/curve)?)?$/.exec(path);
    if (modelMatch) {
      const model = models[Number(modelMatch[1]) - 1];
      if (!model) return json(route, { title: "Not found", status: 404 }, 404);
      const now = Date.now();
      const span = points * 3_600_000 * (points > 24 ? 720 / points : 1);
      const step = span / points;
      const wave = (i: number) => 20 + 10 * Math.sin(i / 25);
      const trend = (series: string[]) => ({
        start: new Date(now - span).toISOString(),
        end: new Date(now).toISOString(),
        raw: false,
        bucket_s: Math.round(step / 1000),
        source: "raw",
        ts: Array.from({ length: points }, (_, i) =>
          new Date(now - (points - i) * step).toISOString(),
        ),
        min: Object.fromEntries(
          series.map((n) => [n, Array.from({ length: points }, (_, i) => wave(i))]),
        ),
        max: Object.fromEntries(
          series.map((n) => [n, Array.from({ length: points }, (_, i) => wave(i) + 2)]),
        ),
      });
      switch (modelMatch[2]) {
        case undefined:
          return json(route, {
            ...model,
            versions: [
              {
                ...model.latest,
                sensors: [],
                params: { cycle_s: 60 },
                error: null,
                training_periods: [],
                validation_period: null,
                mode_filters: [],
                artefact_sha256: null,
                metrics: { startup: { starts: 9, needed: 5 } },
              },
            ],
            approval_required: false,
            alert_rules: [alertRule({ id: 1, kind: "di", tag_id: null, warning: 15, alert: 25 })],
          });
        case "/latest":
          return json(route, {
            version_id: model.id,
            version: 1,
            ts: new Date(now).toISOString(),
            sensors: ["TI1", "PI2", "FI3"].map((t, i) => ({
              tag_id: i + 1,
              source_name: `${model.asset_code}.${t}.PV`,
              description: `${t} sensor ${i + 1}`,
              unit: "°C",
              required: i === 0,
              actual: 70 + i,
              predicted: 68,
              residual: 2 + i,
              z: 1 + i,
              contribution: [0.5, 0.3, 0.2][i],
              dq_status: "Good",
              dq_rule: "none",
              used: true,
              sigma: 2,
              warning: 3,
              alert: 5,
            })),
            zoned: [
              {
                tag_id: 4,
                source_name: `${model.asset_code}.VI4.PV`,
                description: "VI4 casing vibration",
                unit: "mm/s",
                actual: 5,
                zone_ab: 2,
                zone_bc: 4,
                zone_cd: 7,
                zone: "C",
              },
            ],
          });
        case "/starts":
          return json(route, {
            settle_s: 7200,
            learnt: 9,
            sensors: [
              {
                tag_id: 1,
                source_name: `${model.asset_code}.TI1.PV`,
                description: "TI1 sensor 1",
                unit: "°C",
              },
            ],
            starts: [{ at: "2026-10-20T06:00:00Z", learnt: false, settling: false }],
          });
        case "/starts/curve":
          return json(route, {
            start: url.searchParams.get("at"),
            settle_s: 7200,
            band: [0, 1800, 3600, 5400, 7200].map((after_s) => ({
              after_s,
              median: 30 + after_s / 300,
              low: 28 + after_s / 300,
              high: 32 + after_s / 300,
              warn_low: 24 + after_s / 300,
              warn_high: 36 + after_s / 300,
            })),
            actual: [0, 1800, 3600, 5400, 7200].map((after_s) => ({
              after_s,
              value: 31 + after_s / 300,
            })),
          });
        case "/scores":
          return json(route, trend(["di", "health"]));
        case "/status-periods":
          return json(route, []);
        case "/diagnostics": {
          const mode = {
            id: 1,
            asset_type: "pump",
            code: "seal_leak",
            version: 1,
            name: "Seal leak",
            iso_code: "ELP",
            description: "",
            symptoms: [{ role: "temp", direction: "up", weight: 1, need: "usual" }],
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
            updated_at: new Date(now).toISOString(),
            updated_by: null,
            retired_at: null,
          };
          return json(route, {
            model_id: model.id,
            asset_code: "x",
            asset_type: "pump",
            version_id: model.id,
            at: new Date(now).toISOString(),
            note: "",
            cause: {
              mode_id: mode.id,
              name: mode.name,
              confirmed: true,
              not_measured: [],
              explains_largest: true,
            },
            largest: { tag_id: 1, source_name: "TI1", z: 3.5 },
            modes: [
              {
                mode,
                score: 82,
                insufficient_evidence: false,
                supported: true,
                explained: 0.8,
                evaluated_weight: 1,
                total_weight: 1,
                symptoms: [
                  {
                    role: "temp",
                    direction: "up",
                    weight: 1,
                    tag_id: 1,
                    source_name: "TI1",
                    z: 3.5,
                    z_ref: 3,
                    g: 0.83,
                    result: "match",
                  },
                ],
                trend: [{ ts: new Date(now).toISOString(), score: 82 }],
              },
            ],
          });
        }
        case "/outputs": {
          const tags = (url.searchParams.get("tags") ?? "").split(",").filter(Boolean);
          return json(
            route,
            tags.map((t, i) => ({
              ...trend(["actual", "predicted", "residual", "q", "z"]),
              tag_id: i + 1,
              source_name: t,
            })),
          );
        }
      }
    }
    // A page that asks for something nobody answers shows an error, not what is tested.
    expect.soft(`${route.request().method()} ${path}`, "no answer in the stand-in server").toBe("");
    return json(route, { title: "Not found", status: 404 }, 404);
  });
  return { roots, leaves, alerts };
}

interface TreeNode {
  id: number;
  code: string;
  name: string;
  level: string;
  children: TreeNode[];
}

function findNode(nodes: readonly object[], id: number): TreeNode | null {
  for (const n of nodes as TreeNode[]) {
    if (n.id === id) return n;
    const found = findNode(n.children, id);
    if (found) return found;
  }
  return null;
}
