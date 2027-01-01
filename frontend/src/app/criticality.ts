import type { CriticalityBasis } from "../api/types";

export const CONSEQUENCES = [
  ["safety", "Safety"],
  ["environment", "Environment"],
  ["production", "Production"],
  ["repair_cost", "Repair cost"],
] as const;

/** "Safety low, production high, no spare installed. Chosen over A: short runs." */
export function criticalityReason(basis: CriticalityBasis): string {
  const said = CONSEQUENCES.filter(([key]) => basis[key]).map(
    ([key, label]) => `${label} ${basis[key]!.toLowerCase()}`,
  );
  if (basis.spare_installed !== null)
    said.push(basis.spare_installed ? "Spare installed" : "No spare installed");
  const text = said.map((t, i) => (i ? t.charAt(0).toLowerCase() + t.slice(1) : t)).join(", ");
  return basis.reason ? `${text}. Chosen over ${basis.proposed}: ${basis.reason}` : text;
}
