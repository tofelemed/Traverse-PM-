import { api } from "./client";

export type MaintenanceKind =
  "overhaul" | "repair" | "part_replaced" | "realignment" | "sensor_changed" | "other";

export interface MaintenanceIn {
  kind: MaintenanceKind;
  start_at: string;
  end_at: string | null; // null: still under way
  fault_from: string | null; // since when the equipment was not normal
  new_baseline: boolean; // what is normal changed with the work
  description: string;
}

/** Work done on an equipment. */
export interface Maintenance extends MaintenanceIn {
  id: number;
  case_id: number | null; // the case whose closing recorded it
  case_number: string | null;
  recorded_by: string | null;
}

export function fetchMaintenance(assetId: number, signal?: AbortSignal) {
  return api<Maintenance[]>(`/assets/${assetId}/maintenance`, { signal });
}

/** `id`: the entry to correct; null records a new one. */
export function saveMaintenance(
  assetId: number,
  id: number | null,
  body: MaintenanceIn & { seen?: MaintenanceIn },
) {
  return id === null
    ? api<Maintenance>(`/assets/${assetId}/maintenance`, { method: "POST", body })
    : api<Maintenance>(`/maintenance/${id}`, { method: "PUT", body });
}

export function removeMaintenance(id: number) {
  return api<void>(`/maintenance/${id}`, { method: "DELETE" });
}
