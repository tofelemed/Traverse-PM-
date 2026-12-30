import type { AssetNode } from "../../api/types";

const BANDS = ["Alert", "Watch", "Unknown", "Healthy"];

/** The unit that needs attention first: by band, then by the lowest health. */
export function worstUnit(units: readonly AssetNode[]): AssetNode {
  const rank = (n: AssetNode) =>
    (BANDS.indexOf(n.band ?? "") + BANDS.length + 1) % (BANDS.length + 1);
  return [...units].sort((a, b) => rank(a) - rank(b) || (a.health ?? 101) - (b.health ?? 101))[0]!;
}
