import { useQuery } from "@tanstack/react-query";

import {
  type Maintenance,
  type MaintenanceIn,
  type MaintenanceKind,
  fetchMaintenance,
} from "../api/maintenance";

export const MAINTENANCE_LABEL: Record<MaintenanceKind, string> = {
  overhaul: "Overhaul",
  repair: "Repair",
  part_replaced: "Part replaced",
  realignment: "Realignment or balancing",
  sensor_changed: "Sensor changed",
  other: "Other work",
};

/** Work after which the equipment usually runs differently. */
export const CHANGES_NORMAL: ReadonlySet<MaintenanceKind> = new Set([
  "overhaul",
  "part_replaced",
  "realignment",
  "sensor_changed",
]);

export function useMaintenance(assetId: number | undefined) {
  return useQuery({
    queryKey: ["maintenance", assetId],
    queryFn: ({ signal }) => fetchMaintenance(assetId!, signal),
    enabled: assetId !== undefined,
  });
}

interface Span {
  from: number;
  to: number;
}

/**
 * What maintenance leaves out of a model's periods, as the server decides it: from the fault
 * to the end of the work, and everything before work that changed what is normal.
 */
export function leftOut(work: readonly Maintenance[], first: number, last: number): Span[] {
  const spans = work
    .map((w) => ({
      from: Date.parse(w.fault_from ?? w.start_at),
      to: w.end_at ? Date.parse(w.end_at) : last,
      baseline: w.new_baseline,
    }))
    .filter((s) => s.from < last && s.to > first)
    .map((s) => ({ from: s.baseline ? first : Math.max(s.from, first), to: Math.min(s.to, last) }))
    .filter((s) => s.from < s.to)
    .sort((a, b) => a.from - b.from);
  const merged: Span[] = [];
  for (const s of spans) {
    const before = merged.at(-1);
    if (before && s.from <= before.to) before.to = Math.max(before.to, s.to);
    else merged.push({ ...s });
  }
  return merged;
}

/** When the equipment last began to run as it does now; null: no work changed that. */
export function normalSince(work: readonly Maintenance[]): number | null {
  const ends = work.filter((w) => w.new_baseline && w.end_at).map((w) => Date.parse(w.end_at!));
  return ends.length ? Math.max(...ends) : null;
}

/** What is wrong with an entry, by field; empty when it can be saved. */
export function maintenanceProblems(
  entry: Omit<MaintenanceIn, "start_at"> & { start_at: string | null },
): Partial<Record<keyof MaintenanceIn, string>> {
  const at = (iso: string | null) => (iso ? Date.parse(iso) : null);
  const [start, end, fault] = [at(entry.start_at), at(entry.end_at), at(entry.fault_from)];
  const out: Partial<Record<keyof MaintenanceIn, string>> = {};
  if (entry.kind === "other" && !entry.description.trim()) out.description = "Describe the work.";
  if (start === null) out.start_at = "Enter when the work began.";
  if (start !== null && end !== null && end < start) out.end_at = "The work ends before it starts.";
  if (start !== null && fault !== null && fault > start)
    out.fault_from = "The fault begins after the work.";
  return out;
}
