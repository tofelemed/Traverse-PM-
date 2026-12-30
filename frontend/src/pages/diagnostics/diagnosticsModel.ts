/** Pure helpers behind SCR-04 diagnostics and SCR-12 the library (plan 8.2). */

import type { Direction } from "../../api/diagnostics";
import type { User } from "../../api/auth";

export const ARROW: Record<Direction, string> = { up: "↑", down: "↓", any: "any" };

/** "+3.1", "−2.0", "—". */
export function signed(z: number | null): string {
  if (z === null) return "—";
  return `${z >= 0 ? "+" : "−"}${Math.abs(z).toFixed(1)}`;
}

/** ARC §9.2: the failure-mode library is for Model Engineers and Administrators. */
export function canEditLibrary(user: User | null | undefined): boolean {
  return !!user?.roles.some((r) => r.role === "model_engineer" || r.role === "administrator");
}

/** A code from a name: "Thrust bearing wear" → "thrust_bearing_wear". */
export function codeFrom(name: string): string {
  return name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .slice(0, 64);
}
