import { useQuery } from "@tanstack/react-query";

import { fetchUnits } from "../../api/registry";
import { numberField } from "../../app/numbers";

/** The boundaries A/B, B/C and C/D as typed; blank is none. */
export type ZoneTexts = readonly [string, string, string];

export const BOUNDARIES = ["A/B", "B/C", "C/D"] as const;

/** Whether a tag with a role and this unit can carry vibration zone limits. */
export function useTakesZones(role: string | null, unit: string): boolean {
  const units = useQuery({
    queryKey: ["units"],
    queryFn: ({ signal }) => fetchUnits(signal),
    staleTime: Infinity,
  });
  const found = units.data?.flatMap((q) => q.units).find((u) => u.symbol === unit);
  return !!role && !!found?.takes_zones;
}

/** The three boundaries for the API; null when blank. Adds to `problems` what is wrong. */
export function readZones(texts: ZoneTexts, problems: string[]) {
  const [ab, bc, cd] = texts.map((t, i) =>
    numberField(t, `zone limit ${BOUNDARIES[i]}`, problems, true),
  ) as [number | null, number | null, number | null];
  const given = [ab, bc, cd].filter((v) => v !== null);
  if (given.some((v, i) => i > 0 && v <= given[i - 1]!))
    problems.push("The zone limits must rise from A/B to C/D.");
  return { zone_ab: ab, zone_bc: bc, zone_cd: cd };
}
