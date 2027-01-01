import type { Maintenance } from "../src/api/maintenance";

const DAY = 86_400_000;

/** An overhaul four months ago and a repair last week that a case recorded. */
export function maintenanceOf(now: number): Maintenance[] {
  const ago = (days: number) => new Date(now - days * DAY).toISOString();
  return [
    {
      id: 2,
      kind: "repair",
      start_at: ago(6),
      end_at: ago(5.5),
      fault_from: ago(9),
      new_baseline: false,
      description: "Drive-end bearing temperature rising",
      case_id: 4,
      case_number: "C-0004",
      recorded_by: "Maintenance Planner",
    },
    {
      id: 1,
      kind: "overhaul",
      start_at: ago(130),
      end_at: ago(122),
      fault_from: null,
      new_baseline: true,
      description: "",
      case_id: null,
      case_number: null,
      recorded_by: "Reliability Analyst",
    },
  ];
}
