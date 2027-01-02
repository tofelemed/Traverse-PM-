/** Shared reads, cached under the query keys the live event stream refreshes. */
import { useQuery } from "@tanstack/react-query";

import { fetchSensorHealth } from "../api/admin";
import { fetchAllAlerts } from "../api/alerts";
import { fetchAllCases } from "../api/cases";
import { fetchFleetKpis } from "../api/fleet";
import { fetchModels } from "../api/models";
import { fetchRoles } from "../api/registry";
import type { ModelSummary } from "../api/types";

/** Every alert that is not closed. */
export function useOpenAlerts() {
  return useQuery({
    queryKey: ["alerts", "open-all"],
    queryFn: async ({ signal }) => (await fetchAllAlerts({}, signal)).items,
  });
}

export function useModels() {
  return useQuery({ queryKey: ["models", "all"], queryFn: ({ signal }) => fetchModels(signal) });
}

/** The name of a sensor role as the role catalogue has it. `wanted`: false while no role is shown. */
export function useRoleName(wanted: boolean): (code: string) => string {
  const roles = useQuery({
    queryKey: ["roles"],
    queryFn: ({ signal }) => fetchRoles(signal),
    enabled: wanted,
  }).data;
  return (code) => roles?.find((r) => r.code === code)?.name ?? code.replace(/_/g, " ");
}

/** Ten cycles of 60 s with no new score: scoring has stopped, not just paused for a cycle. */
export const STALE_AFTER_MS = 10 * 60_000;

/** Whether a model that says it runs, or settles, has in fact not been scored for so long. The server knows
 * which are late by their own cycle, which may be a long one. */
export function useStopped(): (m: ModelSummary) => boolean {
  const late = useQuery({
    queryKey: ["fleet", "kpis"],
    queryFn: ({ signal }) => fetchFleetKpis(signal),
  }).data?.stale_models;
  return (m) =>
    (m.runtime?.status === "Running" || !!m.runtime?.settling_until) &&
    !!m.runtime.last_cycle &&
    !!late?.includes(m.id) &&
    Date.now() - Date.parse(m.runtime.last_cycle) >= STALE_AFTER_MS;
}

export function useOpenCases() {
  return useQuery({
    queryKey: ["cases", "open"],
    queryFn: ({ signal }) => fetchAllCases({ open_only: true }, signal),
  });
}

/** Every case of one equipment, open and ended. */
export function useCasesOf(asset: { id: number; code: string } | undefined) {
  return useQuery({
    queryKey: ["cases", "asset", asset?.code],
    queryFn: ({ signal }) => fetchAllCases({ asset: asset!.code }, signal),
    enabled: !!asset,
    select: (cases) => cases.filter((c) => c.asset_id === asset!.id), // not of what is below it
  });
}

export const caseIsOpen = (c: { status: string }) =>
  c.status !== "Closed" && c.status !== "Cancelled";

/** Every sensor's status; with `scope` (an asset code), those at or below it. null: the asset
 * is not known yet, so nothing is read. */
export function useSensorHealth(scope?: string | null) {
  return useQuery({
    queryKey: scope === undefined ? ["sensors", "health"] : ["sensors", "health", "below", scope],
    queryFn: ({ signal }) => fetchSensorHealth(signal, scope),
    enabled: scope !== null,
  });
}

export const WINDOWS = [
  { value: "12h", label: "12 h", ms: 12 * 3_600_000 },
  { value: "24h", label: "24 h", ms: 24 * 3_600_000 },
  { value: "7d", label: "7 days", ms: 7 * 86_400_000 },
] as const;
export type WindowKey = (typeof WINDOWS)[number]["value"];

export function windowMs(key: string | null): number {
  return WINDOWS.find((w) => w.value === key)?.ms ?? 7 * 86_400_000;
}
