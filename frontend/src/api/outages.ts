import { api } from "./client";

export interface OutageIn {
  start_at: string;
  end_at: string;
  reason: string;
}

/** A planned outage of an area, a unit or an equipment: everything below it is out too. */
export interface Outage extends OutageIn {
  id: number;
  asset_id: number;
  asset_code: string;
  asset_name: string;
  planned_by: string | null;
  can_change: boolean; // the signed-in user may extend, end or cancel it
}

/**
 * Current and coming outages, the next to start first. `over`: only those an asset is in, its
 * own and those of the places above it. `since`: also those that have ended after this time.
 */
export function fetchOutages(
  { over, since }: { over?: number; since?: string } = {},
  signal?: AbortSignal,
) {
  return api<Outage[]>("/outages", { query: { asset_id: over, since }, signal });
}

export function planOutage(assetId: number, body: OutageIn) {
  return api<Outage>(`/assets/${assetId}/outages`, { method: "POST", body });
}

export function extendOutage(id: number, end_at: string) {
  return api<Outage>(`/outages/${id}`, { method: "PATCH", body: { end_at } });
}

export function endOutage(id: number) {
  return api<Outage>(`/outages/${id}/end`, { method: "POST" });
}

export function cancelOutage(id: number) {
  return api<void>(`/outages/${id}`, { method: "DELETE" });
}
