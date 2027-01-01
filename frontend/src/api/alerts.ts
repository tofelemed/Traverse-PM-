import { api } from "./client";
import type { Page } from "./assets";
import type { Alert, AlertDetail, Judgement, PriorityCell } from "./types";

export interface AlertFilter {
  asset?: string;
  modelId?: number;
  includeClosed?: boolean;
  /** Only alerts that ended without a case and that nobody has judged. */
  toJudge?: boolean;
  limit?: number;
  states?: readonly string[];
  priorities?: readonly string[];
  severities?: readonly string[];
  kind?: "di" | "sensor";
  urgencies?: readonly string[];
  hasCase?: boolean;
  cursor?: string | null;
  sort?: string;
}

function alertQuery(filter: AlertFilter): string {
  const params = new URLSearchParams();
  if (filter.asset) params.set("asset", filter.asset);
  if (filter.modelId) params.set("model_id", String(filter.modelId));
  if (filter.includeClosed) params.set("include_closed", "true");
  if (filter.toJudge) params.set("to_judge", "true");
  if (filter.kind) params.set("kind", filter.kind);
  if (filter.cursor) params.set("cursor", filter.cursor);
  if (filter.sort && filter.sort !== "default") params.set("sort", filter.sort);
  params.set("limit", String(filter.limit ?? 100));
  for (const s of filter.states ?? []) params.append("state", s);
  for (const p of filter.priorities ?? []) params.append("priority", p);
  for (const s of filter.severities ?? []) params.append("severity", s);
  for (const u of filter.urgencies ?? []) params.append("urgency", u);
  if (filter.hasCase !== undefined) params.set("has_case", String(filter.hasCase));
  return params.toString();
}

/** One page of the alert list (unacknowledged first, then priority, then age). */
export function fetchAlerts(filter: AlertFilter = {}, signal?: AbortSignal): Promise<Page<Alert>> {
  return api<Page<Alert>>(`/alerts?${alertQuery(filter)}`, { signal });
}

/** Every alert matching the filter, page by page (at most `max`). */
export async function fetchAllAlerts(
  filter: AlertFilter,
  signal?: AbortSignal,
  max = 10_000,
): Promise<{ items: Alert[]; truncated: boolean }> {
  const items: Alert[] = [];
  let cursor: string | null = null;
  do {
    const page: Page<Alert> = await fetchAlerts({ ...filter, cursor, limit: 1000 }, signal);
    items.push(...page.items);
    cursor = page.next_cursor;
  } while (cursor && items.length < max);
  return { items, truncated: cursor !== null };
}

/** UCS §6.6: the configured longest shelf. */
export function fetchAlertSettings(signal?: AbortSignal): Promise<{ max_shelve_days: number }> {
  return api<{ max_shelve_days: number }>("/alerts/settings", { signal });
}

export function fetchAlert(id: number, signal?: AbortSignal): Promise<AlertDetail> {
  return api<AlertDetail>(`/alerts/${id}`, { signal });
}

export function fetchPriorityMatrix(signal?: AbortSignal): Promise<PriorityCell[]> {
  return api<PriorityCell[]>("/priority-matrix", { signal });
}

/** Change one cell; the answer is the open alerts whose priority changed. */
export function savePriority(cell: PriorityCell): Promise<Alert[]> {
  return api<Alert[]>("/priority-matrix", { method: "PUT", body: cell });
}

/** Shelve alerts; `requestReview` also asks the model engineers to retrain (UC-09 3a). */
export function shelveAlerts(
  ids: readonly number[],
  reason: string,
  minutes: number,
  requestReview = false,
): Promise<Alert[]> {
  return api<Alert[]>("/alerts/shelve", {
    method: "POST",
    body: { ids, reason, minutes, request_review: requestReview },
  });
}

export function unshelveAlerts(ids: readonly number[]): Promise<Alert[]> {
  return api<Alert[]>("/alerts/unshelve", { method: "POST", body: { ids } });
}

/** What someone saw at the equipment, kept in the alert's history; its state does not change. */
export function addObservation(id: number, text: string): Promise<Alert[]> {
  return api<Alert[]>(`/alerts/${id}/observations`, { method: "POST", body: { text } });
}

/** Acknowledge alerts (ISA-18.2: explicit; viewing never acknowledges). `judgement` is for
 * those among them that have already ended. */
export function acknowledgeAlerts(
  ids: readonly number[],
  comment: string | null,
  judgement: Judgement | null = null,
): Promise<Alert[]> {
  return api<Alert[]>("/alerts/ack", {
    method: "POST",
    body: { ids, comment: comment || null, judgement },
  });
}

/** Say what alerts that ended without a case turned out to be. */
export function judgeAlerts(
  ids: readonly number[],
  judgement: Judgement,
  comment: string | null,
): Promise<Alert[]> {
  return api<Alert[]>("/alerts/judge", {
    method: "POST",
    body: { ids, judgement, comment: comment || null },
  });
}
