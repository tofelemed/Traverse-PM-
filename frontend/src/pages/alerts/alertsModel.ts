/** Pure helpers behind the alert list (SCR-02). */

import type { AlertFilter } from "../../api/alerts";
import type { Alert } from "../../api/types";
import { latestStart } from "../../app/actBy";
import { lowerFirst, shortTag } from "../../app/words";

export const STATES = [
  ["Active-Unacknowledged", "Active · unack"],
  ["Active-Acknowledged", "Active · ack"],
  ["RTN-Unacknowledged", "RTN · unack"],
  ["Shelved", "Shelved"],
  ["Out of service", "Out of service"],
] as const;
export const PRIORITIES = ["P1", "P2", "P3", "P4"] as const;
export const SEVERITIES = ["Alert", "Warning"] as const;
/** The server's sort orders (default: unacknowledged first, then priority, then age). */
export const SORTS = [
  ["default", "Unacknowledged first"],
  ["newest", "Newest first"],
  ["oldest", "Oldest first"],
  ["priority", "Priority"],
  ["severity", "Severity"],
  ["urgency", "Forecast urgency"],
  ["persistence", "Persistence"],
  ["case", "Linked case"],
] as const;
export type Sort = (typeof SORTS)[number][0];
export const URGENCIES = ["Immediate", "High", "Medium", "Low", "None"] as const;

/** The list's filters, as they live in the URL (PDS §2.2: every state in the URL). */
export interface ListFilter {
  scope: string | null; // asset code
  states: string[];
  priorities: string[];
  severities: string[];
  kind: "di" | "sensor" | null;
  urgencies: string[];
  hasCase: "yes" | "no" | null;
  closed: boolean;
  sort: Sort;
}

const KEYS = [
  "scope",
  "state",
  "priority",
  "severity",
  "kind",
  "urgency",
  "case",
  "closed",
  "sort",
] as const;

export function readFilter(params: URLSearchParams): ListFilter {
  const list = (key: string, allowed: readonly string[]) =>
    params.getAll(key).filter((v) => allowed.includes(v));
  const kind = params.get("kind");
  const sort = SORTS.find(([v]) => v === params.get("sort"))?.[0] ?? "default";
  return {
    scope: params.get("scope") || null,
    states: list(
      "state",
      STATES.map(([v]) => v),
    ),
    priorities: list("priority", PRIORITIES),
    severities: list("severity", SEVERITIES),
    kind: kind === "di" || kind === "sensor" ? kind : null,
    urgencies: list("urgency", URGENCIES),
    hasCase: params.get("case") === "yes" ? "yes" : params.get("case") === "no" ? "no" : null,
    closed: params.get("closed") === "true",
    sort,
  };
}

/** Write a filter into URL parameters, keeping everything else (time range, alert). */
export function writeFilter(params: URLSearchParams, filter: ListFilter): URLSearchParams {
  const next = new URLSearchParams(params);
  KEYS.forEach((k) => next.delete(k));
  if (filter.scope) next.set("scope", filter.scope);
  filter.states.forEach((s) => next.append("state", s));
  filter.priorities.forEach((p) => next.append("priority", p));
  filter.severities.forEach((s) => next.append("severity", s));
  if (filter.kind) next.set("kind", filter.kind);
  filter.urgencies.forEach((u) => next.append("urgency", u));
  if (filter.hasCase) next.set("case", filter.hasCase);
  if (filter.closed) next.set("closed", "true");
  if (filter.sort !== "default") next.set("sort", filter.sort);
  return next;
}

/** The watch list is the alert list's warnings: `severity=Warning` in the URL. */
export function isWatchList(filter: ListFilter): boolean {
  return filter.severities.length === 1 && filter.severities[0] === "Warning";
}

/** The open alerts of the list. */
export function toApiFilter(filter: ListFilter): AlertFilter {
  return {
    asset: filter.scope ?? undefined,
    states: filter.states,
    priorities: filter.priorities,
    severities: [isWatchList(filter) ? "Warning" : "Alert"],
    kind: filter.kind ?? undefined,
    urgencies: filter.urgencies,
    hasCase: filter.hasCase === null ? undefined : filter.hasCase === "yes",
    sort: filter.sort,
  };
}

/** A state is one of an open alert, so with a state chosen there are no closed ones. */
export const wantsClosed = (filter: ListFilter) => filter.closed && filter.states.length === 0;

/** The closed alerts of the list. What ranks an open alert says nothing about a closed one. */
export function closedFilter(filter: ListFilter): AlertFilter {
  const byTime = filter.sort === "oldest" || filter.sort === "priority";
  return {
    ...toApiFilter(filter),
    includeClosed: true,
    states: ["Normal"],
    sort: byTime ? filter.sort : "newest",
  };
}

// ---- saved filters, per user (PDS §4.2) ----

export interface SavedFilter {
  name: string;
  query: string; // the filter's URL parameters
}

function storageKey(username: string): string {
  return `pmp.alertFilters.${username}`;
}

export function loadSaved(username: string): SavedFilter[] {
  try {
    const raw = localStorage.getItem(storageKey(username));
    const parsed: unknown = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed)
      ? parsed.filter(
          (f): f is SavedFilter =>
            typeof f === "object" &&
            f !== null &&
            typeof (f as SavedFilter).name === "string" &&
            typeof (f as SavedFilter).query === "string",
        )
      : [];
  } catch {
    return [];
  }
}

export function storeSaved(username: string, filters: readonly SavedFilter[]): void {
  try {
    localStorage.setItem(storageKey(username), JSON.stringify(filters));
  } catch {
    // storage blocked: saved filters last for this page only
  }
}

/** Only the filter part of the URL, for saving. */
export function filterQuery(filter: ListFilter): string {
  return writeFilter(new URLSearchParams(), filter).toString();
}

// ---- live updates without re-sorting under the cursor (PDS §6) ----

export interface Shown {
  rows: Alert[]; // in the order the user is looking at, with fresh values
  incoming: number; // alerts not shown yet ("3 new alerts")
}

/** "5 of 5"; "—" while shelved or out of service, or without a rule memory. */
export function persistenceText(alert: Alert): string {
  if (alert.state === "Shelved" || alert.state === "Out of service") return "—";
  if (alert.persistence_n === null || alert.persistence_m === null) return "—";
  return `${alert.persistence_n} of ${alert.persistence_m}`;
}

const LIMIT_RULE = { alarm: "alarm limit", startup: "start-up range" } as const;

/** The rule, and the version of the model when that raised it: "TI-1012, model v3",
 * "VI-1012, zone D". For a list that names the equipment beside it. */
export function ruleText(alert: Alert): string {
  const worst = alert.conditions?.[0];
  const rule = alert.kind === "di" ? "DI" : shortTag(alert.tag ?? "sensor");
  if (worst && worst.source !== "model")
    return `${rule}, ${worst.source === "zone" ? lowerFirst(worst.text.split(",")[0]!) : LIMIT_RULE[worst.source]}`;
  return alert.version ? `${rule}, model v${alert.version}` : rule;
}

/** "K-101 v3 · DI", "P-104A v1 · TI-1044". */
export function modelText(alert: Alert): string {
  return `${alert.asset_code}${alert.version ? " " : " · "}${ruleText(alert)}`;
}

const SHELVE_FOR: readonly (readonly [number, string])[] = [
  [60, "1 hour"],
  [4 * 60, "4 hours"],
  [8 * 60, "8 hours"],
  [24 * 60, "24 hours"],
  [3 * 24 * 60, "3 days"],
  [7 * 24 * 60, "7 days"],
  [14 * 24 * 60, "14 days"],
  [30 * 24 * 60, "30 days"],
];

/** The shelf lengths up to the configured maximum, the longest one marked. */
export function shelveChoices(maxDays: number): (readonly [number, string])[] {
  const max = maxDays * 24 * 60;
  const choices = SHELVE_FOR.filter(([m]) => m < max);
  return [...choices, [max, `${maxDays} day${maxDays === 1 ? "" : "s"} (the most allowed)`]];
}
/** Whether somebody still has to acknowledge the alert. A warning asks nobody (ISA-18.2). */
export function needsAck(a: Alert): boolean {
  return a.severity !== "Warning" && a.state.endsWith("-Unacknowledged");
}

/** Which of the selected alerts take each action; the server takes all of a list or none. */
export function applicable(selected: readonly Alert[]) {
  return {
    ack: selected.filter(needsAck),
    // UCS Figure 6: only an active alert can be shelved.
    shelve: selected.filter((a) => a.state.startsWith("Active-")),
    unshelve: selected.filter((a) => a.state === "Shelved"),
  };
}

/** Most urgent first: not acknowledged, then active before returned, then priority, then the
 * equipment's own deviation before one sensor's, then the newest. */
export function byUrgency(a: Alert, b: Alert): number {
  const rank = (x: Alert) => [
    needsAck(x) ? 0 : 1,
    x.state.startsWith("Active-") ? 0 : 1,
    Number((x.priority ?? "P9").slice(1)),
    x.kind === "di" ? 0 : 1,
    -Date.parse(x.raised_at),
  ];
  const [p, q] = [rank(a), rank(b)];
  const i = p.findIndex((v, k) => v !== q[k]);
  return i < 0 ? b.id - a.id : p[i]! - q[i]!;
}

/** One group per equipment, in the order of the list. The most urgent alert stands for the
 * group, so a row can never read "Acknowledged" while one of its alerts is not. */
export function groupByEquipment(rows: readonly Alert[]): { lead: Alert; rest: Alert[] }[] {
  const groups = new Map<number, Alert[]>();
  rows.forEach((a) => groups.set(a.asset_id, [...(groups.get(a.asset_id) ?? []), a]));
  return [...groups.values()].map((all) => {
    const lead = [...all].sort(byUrgency)[0]!;
    return { lead, rest: all.filter((a) => a.id !== lead.id) };
  });
}

/** The alert whose limit comes first. A closed group shows this one's forecast, so that it does
 * not read "No forecast" while an alert under it has one. */
export function soonestLimit(alerts: readonly Alert[]): Alert {
  const rank = (a: Alert) => {
    const i = a.held_until ? -1 : URGENCIES.findIndex((u) => u === a.forecast_urgency);
    return i < 0 ? URGENCIES.length : i;
  };
  const hours = (a: Alert) => a.forecast_lower_h ?? Infinity;
  return alerts.reduce((best, a) => {
    const by = rank(a) - rank(best);
    return by < 0 || (by === 0 && hours(a) < hours(best)) ? a : best;
  });
}

const PRIORITY_DAYS: Record<string, number> = { P1: 3, P2: 7 };

/** The due date a case is offered, YYYY-MM-DD: by priority, or the latest day to start if that
 * is earlier ("Act by" of the case); today at the earliest. */
export function proposedDue(
  alerts: readonly Alert[],
  priority: string,
  now = Date.now(),
  leadDays = 0,
): string {
  const starts = alerts.flatMap((a) =>
    a.limit_at ? [latestStart(Date.parse(a.limit_at), leadDays)] : [],
  );
  const days = [latestStart(now, -(PRIORITY_DAYS[priority] ?? 14)), ...starts].sort();
  const today = latestStart(now, 0);
  return days[0]! < today ? today : days[0]!;
}
