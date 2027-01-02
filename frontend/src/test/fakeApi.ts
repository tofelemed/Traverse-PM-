import { vi } from "vitest";

import type { User } from "../api/auth";
import { NO_BROKER, NO_SCORES } from "./answers";
import { offContract } from "./contract";

/** A stand-in for the web role: routes `METHOD /path` to handlers and records requests. */
export interface Call {
  method: string;
  path: string;
  query: URLSearchParams;
  headers: Record<string, string>;
  body: unknown;
}

/** What the server does: an answer, no answer yet, or a connection that fails. */
export type Handler = (
  call: Call,
) => { status: number; body?: unknown; wrongOnPurpose?: boolean } | "waiting" | "cut";

const VIEW = { view: "yes", own_subscriptions: "yes" } as const;
const ANALYST = {
  ...VIEW,
  observe: "yes",
  alert_actions: "yes",
  record_maintenance: "yes",
  plan_outage: "yes",
  run_forecasts: "yes",
  manage_cases: "yes",
  work_on_cases: "yes",
  sensor_exclusion: "yes",
} as const;
const ENGINEER = {
  ...ANALYST,
  registry: "yes",
  data_quality_rules: "yes",
  models: "yes",
  failure_modes: "yes",
} as const;

/** The ARC §9.2 matrix per role, as /auth/me returns it. */
const PERMISSIONS: Record<string, User["permissions"]> = {
  viewer: VIEW,
  operator: {
    ...VIEW,
    observe: "yes",
    alert_actions: "yes",
    record_maintenance: "yes",
    plan_outage: "yes",
  },
  manager: VIEW,
  analyst: ANALYST,
  maintenance: {
    ...VIEW,
    observe: "assigned",
    record_maintenance: "yes",
    plan_outage: "yes",
    manage_cases: "assigned",
    work_on_cases: "assigned",
  },
  model_engineer: ENGINEER,
  administrator: { ...ENGINEER, administration: "yes", audit_log: "yes" },
};

/** The signed-in user with one plant-wide role. */
export function asRole(role: string): User {
  return {
    id: 1,
    username: "admin",
    display_name: "Administrator",
    email: null,
    roles: [{ role, scope_asset_id: null }],
    permissions: PERMISSIONS[role]!,
  };
}

export const ADMIN = asRole("administrator");

export const ASSETS = [
  { id: 1, code: "DEMO", name: "Demo enterprise", level: "enterprise", parent_id: null },
  { id: 5, code: "SA-AMM", name: "Ammonia unit", level: "unit", parent_id: 3 },
  { id: 6, code: "K-101", name: "Syngas compressor K-101", level: "equipment", parent_id: 5 },
  { id: 7, code: "P-104A", name: "BFW pump P-104A", level: "equipment", parent_id: 5 },
].map((a) => ({
  criticality: null,
  criticality_basis: null,
  asset_type: null,
  description: "",
  ...a,
}));

function node(
  id: number,
  code: string,
  name: string,
  level: string,
  band: string | null,
  health: number | null,
  children: unknown[] = [],
  extra: Record<string, unknown> = {},
) {
  return {
    id,
    code,
    name,
    level,
    criticality: null,
    criticality_basis: null,
    asset_type: null,
    asset_type_name: null,
    open_alerts: 0,
    band,
    health,
    counts: {},
    worst: null,
    models: [],
    children,
    ...extra,
  };
}

/** Demo-like hierarchy: Site A with K-101 (Alert), P-104A (Watch), P-202 (Unknown); Utilities healthy. */
export const TREE = [
  node(
    1,
    "DEMO",
    "Demo enterprise",
    "enterprise",
    "Alert",
    28,
    [
      node(
        5,
        "SA-AMM",
        "Ammonia unit",
        "unit",
        "Alert",
        28,
        [
          node(6, "K-101", "Syngas compressor K-101", "equipment", "Alert", 28, [], {
            asset_type_name: "Centrifugal compressor",
            open_alerts: 3,
            counts: { Alert: 1 },
            models: [
              {
                model_id: 1,
                name: "main",
                band: "Alert",
                health: 28,
                status: "Running",
                reason: null,
                last_cycle: null,
              },
            ],
          }),
          node(7, "P-104A", "BFW pump P-104A", "equipment", "Watch", 67, [], {
            asset_type_name: "Centrifugal pump",
            open_alerts: 2,
            counts: { Watch: 1 },
            models: [
              {
                model_id: 2,
                name: "main",
                band: "Watch",
                health: 67,
                status: "Running",
                reason: null,
                last_cycle: null,
              },
            ],
          }),
          node(8, "P-202", "Carbamate pump P-202", "equipment", "Unknown", null, [], {
            counts: { Unknown: 1 },
            models: [
              {
                model_id: 3,
                name: "main",
                band: "Unknown",
                health: null,
                status: "Insufficient data",
                reason: "Insufficient data: Required sensor not usable",
                last_cycle: null,
              },
            ],
          }),
        ],
        { open_alerts: 5, counts: { Alert: 1, Watch: 1, Unknown: 1 } },
      ),
      node(
        9,
        "SA-UTIL",
        "Utilities",
        "unit",
        "Healthy",
        91,
        [
          node(10, "E-110", "Waste-heat boiler E-110", "equipment", "Healthy", 91, [], {
            counts: { Healthy: 1 },
            models: [
              {
                model_id: 4,
                name: "main",
                band: "Healthy",
                health: 91,
                status: "Running",
                reason: null,
                last_cycle: null,
              },
            ],
          }),
        ],
        { counts: { Healthy: 1 } },
      ),
    ],
    { open_alerts: 5, counts: { Alert: 1, Watch: 1, Unknown: 1, Healthy: 1 } },
  ),
];

function model(id: number, asset: string, band: string, di: number | null, status = "Running") {
  return {
    id,
    asset_code: asset,
    name: "main",
    description: "",
    latest: {
      id,
      version: 1,
      status: "Deployed",
      algorithm: "median",
      created_at: "2026-10-01T00:00:00Z",
    },
    in_service: {
      id,
      version: 1,
      status: "Deployed",
      algorithm: "median",
      created_at: "2026-10-01T00:00:00Z",
    },
    runtime: {
      status,
      reason: null,
      since: "2026-10-01T00:00:00Z",
      last_cycle: "2026-10-21T08:15:00Z",
      version_id: id,
      band,
      di,
      health: null,
    },
  };
}

export const MODELS = [
  model(1, "K-101", "Alert", 36.2),
  model(2, "P-104A", "Watch", 19.1),
  model(3, "P-202", "Unknown", null, "Insufficient data"),
  model(4, "E-110", "Healthy", 7.7),
];

function alert(
  id: number,
  asset: string,
  kind: "di" | "sensor",
  priority: string,
  raised: string,
  tag: string | null = null,
) {
  return {
    id,
    model_id: 1,
    model: "main",
    asset_id: 6,
    asset_code: asset,
    kind,
    tag_id: tag ? 99 : null,
    tag,
    state: "Active-Unacknowledged",
    severity: priority === "P1" ? "Alert" : "Warning",
    priority,
    raised_at: raised,
    condition_active: true,
    ack_at: null,
    shelved_until: null,
    shelve_reason: null,
    closed_at: null,
    cleared_at: null,
    asset_path: `Site A / Ammonia unit / ${asset}`,
    version: 1,
    di: 36.2,
    health: 28,
    persistence_n: 5,
    persistence_m: 5,
  };
}

export const ALERTS = [
  {
    ...alert(1, "K-101", "di", "P1", "2026-10-20T00:01:00Z"),
    forecast_urgency: "High",
    forecast_lower_h: 100,
    forecast_upper_h: 220,
  },
  alert(7, "P-104A", "sensor", "P3", "2026-10-20T08:30:00Z", "P104A.TI1044.PV"),
];

export const KPIS = {
  open_cases: 3,
  assets_by_band: { Alert: 2, Watch: 2, Unknown: 1, Healthy: 3 },
  open_alerts: { P1: 2 },
  warnings: 1,
  unacknowledged_alerts: { P1: 2 },
  sensors_by_status: { Good: 55, Failure: 5 },
  models_by_status: { Running: 7 },
  stale_models: [] as number[],
  last_cycle: "2026-10-21T08:15:00Z",
};

/** Requests no route answered. A page that turns "not found" into "none" would pass a test
 * that leaves them out, so setup.ts fails the test instead. */
let missed: string[] = [];
/** Answers the real API would not give, and requests it would not take. */
let wrong: string[] = [];

export function takeMistakes(): string[] {
  const found = [...missed.map((m) => `${m}: no answer`), ...wrong];
  missed = [];
  wrong = [];
  return [...new Set(found)];
}

export function fakeApi(routes: Record<string, Handler>) {
  const calls: Call[] = [];
  const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(
      input instanceof Request ? input.url : input.toString(),
      "http://localhost",
    );
    const method = init?.method ?? "GET";
    const path = url.pathname.replace(/^\/api\/v1/, "");
    const headers = Object.fromEntries(Object.entries(init?.headers ?? {})) as Record<
      string,
      string
    >;
    const call: Call = {
      method,
      path,
      query: url.searchParams,
      headers,
      body:
        typeof init?.body === "string"
          ? JSON.parse(init.body)
          : init?.body instanceof FormData
            ? init.body
            : undefined,
    };
    calls.push(call);
    const handler = routes[`${method} ${path}`];
    if (!handler) missed.push(`${method} ${path}`);
    const answer = handler
      ? handler(call)
      : { status: 404, body: { title: "Not found", status: 404 } };
    if (answer === "waiting") return new Promise<Response>(() => undefined);
    if (answer === "cut") return Promise.reject(new TypeError("Failed to fetch"));
    const { status } = answer;
    let body = answer.body === undefined ? {} : answer.body;
    // What every refusal of the API carries; a test names only what it is about.
    if (status >= 400) body = { type: "about:blank", code: "refused", status, ...(body as object) };
    if (handler && !answer.wrongOnPurpose)
      wrong.push(
        ...offContract({
          method,
          path,
          query: url.searchParams,
          sent: call.body instanceof FormData ? undefined : call.body,
          status,
          answer: JSON.parse(JSON.stringify(body)) as unknown,
        }),
      );
    return Promise.resolve(
      new Response(status === 204 ? null : JSON.stringify(body), {
        status,
        headers: { "Content-Type": "application/json" },
      }),
    );
  });
  vi.stubGlobal("fetch", fetchMock);
  return { calls, fetchMock };
}

const nothing = () => ({ status: 200, body: [] });
const noItems = () => ({ status: 200, body: { items: [], next_cursor: null } });

/** One model as its own page reads it, and its readings: no scores, nothing diagnosed. */
function modelRoutes(m: (typeof MODELS)[number]): Record<string, Handler> {
  return {
    [`GET /models/${m.id}`]: () => ({
      status: 200,
      body: { ...m, versions: [], alert_rules: [], approval_required: false },
    }),
    [`GET /models/${m.id}/latest`]: () => ({
      status: 200,
      body: { version_id: m.id, version: 1, ts: null, sensors: [] },
    }),
    [`GET /models/${m.id}/scores`]: () => ({
      status: 200,
      body: NO_SCORES,
    }),
    [`GET /models/${m.id}/diagnostics`]: () => ({
      status: 200,
      body: {
        model_id: m.id,
        asset_code: m.asset_code,
        asset_type: null,
        version_id: m.id,
        at: null,
        note: "",
        cause: null,
        largest: null,
        modes: [],
      },
    }),
  };
}

/** A plant where nothing has been set up or has happened beyond TREE, MODELS and ALERTS. */
export const QUIET: Record<string, Handler> = {
  "GET /plant/time-zone": () => ({ status: 200, body: { time_zone: "UTC" } }),
  "GET /cases": () => ({ status: 200, body: { items: [], next_cursor: null, total: 0 } }),
  "GET /cases/totals": () => ({
    status: 200,
    body: { total: 0, open: 0, action_required: 0, overdue: 0, closed_30d: 0 },
  }),
  "GET /cases/similar": nothing,
  "GET /models/scores": nothing,
  "GET /sensors/health": noItems,
  "GET /model-reviews": nothing,
  "GET /asset-types": nothing,
  "GET /model-templates": nothing,
  "GET /tags": noItems,
  "GET /calculated-values": nothing,
  "GET /tags/coverage": nothing,
  "GET /unmapped-tags": noItems,
  "GET /gateway-sources": nothing,
  "GET /ingest/rejects": nothing,
  "GET /ingest/health": () => ({
    status: 200,
    body: {
      checked_at: "2026-10-21T08:16:00Z",
      sources: [],
      tags: [],
      broker: NO_BROKER,
      results: NO_BROKER,
      topic_prefix: "pm/v1",
      accepted_24h: 0,
      rejected_24h: 0,
    },
  }),
  "GET /ops/alerts": nothing,
  "GET /actions": nothing,
  "GET /library": nothing,
  "GET /dq/rules": () => ({
    status: 200,
    body: { scope: "", version: 0, overrides: {}, comment: "", created_at: null, defaults: {} },
  }),
  "GET /ingest/backfill": nothing,
  "GET /import-profiles": nothing,
  "GET /standard-content": () => ({ status: 200, body: { release: "0.2.0", items: [] } }),
  "GET /plant/currency": () => ({ status: 200, body: { currency: null } }),
  "GET /reports/breakdown": nothing,
  "GET /reports/repeated-findings": nothing,
  "GET /reports/open-risk": nothing,
  "GET /reports/alert-quality": () => ({
    status: 200,
    body: { alerts: 0, frequent: [], returning: [], standing: [] },
  }),
  "GET /outages": nothing,
  "GET /reports/indicators": () => ({
    status: 200,
    body: {
      start: "2026-09-21T08:16:00Z",
      end: "2026-10-21T08:16:00Z",
      scope: null,
      alerts: 0,
      warnings: 0,
      judged: 0,
      false_alerts: 0,
      false_share: null,
      model_weeks: 0,
      false_per_model_week: null,
      false_target: 1,
      cases_closed: 0,
      true_findings: 0,
      median_lead_h: null,
      median_first_lead_h: null,
      detected_late: 0,
      lead_cases: 0,
      accuracy: null,
      ranked: 0,
      median_cycle_h: null,
      avoided: 0,
      failures_announced: 0,
      failures_late: 0,
      failures_missed: 0,
      value: 0,
      valued: 0,
      currency: null,
    },
  }),
  "GET /users": nothing,
  "GET /roles": nothing,
  "GET /audit": noItems,
  "GET /library/coverage": () => ({ status: 200, body: { asset_type: null, modes: [] } }),
  ...Object.fromEntries(ASSETS.map((a) => [`GET /assets/${a.id}/maintenance`, nothing])),
  ...MODELS.map(modelRoutes).reduce((all, routes) => ({ ...all, ...routes }), {}),
};

/** A session that starts signed out and signs in with admin / correct-horse-battery. */
export function sessionRoutes(signedIn = false): Record<string, Handler> {
  let session = signedIn;
  return {
    ...QUIET,
    "GET /auth/me": () =>
      session
        ? { status: 200, body: { user: ADMIN, csrf_token: "csrf-1", version: "9.8.7" } }
        : { status: 401, body: { title: "Not signed in", status: 401 } },
    "POST /auth/login": (call) => {
      const { username, password } = call.body as { username: string; password: string };
      if (username === "admin" && password === "correct-horse-battery") {
        session = true;
        return { status: 200, body: { user: ADMIN, csrf_token: "csrf-2" } };
      }
      return {
        status: 401,
        body: { title: "Sign-in failed", status: 401, detail: "Wrong username or password." },
      };
    },
    "POST /auth/logout": () => {
      session = false;
      return { status: 204 };
    },
    "GET /assets": (call) =>
      call.query.get("tree") === "true"
        ? { status: 200, body: TREE }
        : { status: 200, body: { items: ASSETS, next_cursor: null } },
    "GET /fleet/kpis": () => ({ status: 200, body: KPIS }),
    "GET /models": () => ({ status: 200, body: MODELS }),
    "GET /alerts": () => ({ status: 200, body: { items: ALERTS, next_cursor: null } }),
  };
}

/** The unit catalogue, for every form that asks for a unit. */
export const unitRoutes: Record<string, Handler> = {
  "GET /units": () => ({
    status: 200,
    body: [
      {
        code: "temperature",
        name: "Temperature",
        units: [
          { symbol: "°C", name: "degree Celsius", takes_zones: false },
          { symbol: "°F", name: "degree Fahrenheit", takes_zones: false },
        ],
      },
      {
        code: "current",
        name: "Electric current",
        units: [{ symbol: "A", name: "ampere", takes_zones: false }],
      },
      {
        code: "vibration_velocity",
        name: "Vibration velocity",
        units: [{ symbol: "mm/s", name: "millimetre per second", takes_zones: true }],
      },
    ],
  }),
};
