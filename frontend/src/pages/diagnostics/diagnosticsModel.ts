/** Pure helpers behind SCR-04 diagnostics and SCR-12 the library (plan 8.2). */

import type { Direction, Need } from "../../api/diagnostics";
import type { User } from "../../api/auth";
import { can } from "../../app/permissions";

export const ARROW: Record<Direction, string> = { up: "↑", down: "↓", any: "any" };

/** What a symptom is expected to do. */
export const DIRECTION: Record<Direction, string> = { up: "Rise", down: "Fall", any: "Any" };

/** What happens to the mode when the symptom is not measured. */
export const NEED: Record<Need, string> = {
  usual: "Less certain",
  key: "Not judged",
  extra: "Left out",
};

/** "+3.1", "−2.0", "—". */
export function signed(z: number | null): string {
  if (z === null) return "—";
  return `${z >= 0 ? "+" : "−"}${Math.abs(z).toFixed(1)}`;
}

/** ARC §9.2: the failure-mode library is for Model Engineers and Administrators. */
export function canEditLibrary(user: User | null | undefined): boolean {
  return can(user, "failure_modes");
}

/** A code from a name: "Thrust bearing wear" → "thrust_bearing_wear". */
export function codeFrom(name: string): string {
  return name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .slice(0, 64);
}
