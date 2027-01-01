import type { Comparison } from "../../api/assets";
import type { AssetNode } from "../../api/types";
import { find, nodesAbove, nodesOfLevel } from "../../app/scope";
import type { Pt } from "../../components/Chart";

/** Lines beside that of the machine itself: more cannot be told apart. */
export const MAX_OTHERS = 3;
/** One line style per place, the same in every chart of the page. */
export const LINES = ["m1", "m2", "m3", "m4"] as const;

export interface Alike {
  node: AssetNode;
  sameUnit: boolean;
}

const unitOf = (tree: readonly AssetNode[], id: number) =>
  nodesAbove(tree, id)
    .reverse()
    .find((n) => n.level === "unit")?.id;

/** The other equipment of one type that the user may see, that of the same unit first. */
export function sameType(tree: readonly AssetNode[], id: number): Alike[] {
  const own = find(tree, id);
  if (!own?.asset_type) return [];
  const unit = unitOf(tree, id);
  return nodesOfLevel(tree, "equipment")
    .filter((n) => n.id !== id && n.asset_type === own.asset_type)
    .map((node) => ({ node, sameUnit: unit !== undefined && unitOf(tree, node.id) === unit }))
    .sort((a, b) => Number(b.sameUnit) - Number(a.sameUnit));
}

/** The machines beside this one: those in the address, or those of its own unit. */
export function chosenOthers(asked: string | null, alike: readonly Alike[]): number[] {
  if (asked === null)
    return alike
      .filter((a) => a.sameUnit)
      .slice(0, MAX_OTHERS)
      .map((a) => a.node.id);
  const known = new Set(alike.map((a) => a.node.id));
  return [...new Set(asked.split(",").map(Number))]
    .filter((i) => known.has(i))
    .slice(0, MAX_OTHERS);
}

/** The values of one machine, each in the middle of its step; null breaks the line. */
export const linePoints = (c: Comparison, values: readonly (number | null)[]): Pt[] =>
  c.ts.map((t, i) => [Date.parse(t) + c.step_s * 500, values[i] ?? null]);
