import type { AssetNode } from "../../api/types";

const BANDS = ["Alert", "Watch", "Unknown", "Healthy"];

/** The units in the order they need attention: by band, then by the lowest health. A unit
 * without monitored equipment comes last. */
export function worstFirst(units: readonly AssetNode[]): AssetNode[] {
  const rank = (n: AssetNode) => (n.band ? BANDS.indexOf(n.band) : BANDS.length);
  return [...units].sort((a, b) => rank(a) - rank(b) || (a.health ?? 101) - (b.health ?? 101));
}
