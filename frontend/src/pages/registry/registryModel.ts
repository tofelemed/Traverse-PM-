import type { Asset } from "../../api/assets";
import type { User } from "../../api/auth";
import { can } from "../../app/permissions";
import { LEVELS, type Level } from "../../api/registry";

/** ARC §9.2: the registry and its imports are changed by Model Engineers and Administrators. */
export function canEditRegistry(user: User | null | undefined): boolean {
  return can(user, "registry");
}

/** The levels a new asset may have under `parent` (at the top: an enterprise or a site). */
export function levelsBelow(parent: string | null): Level[] {
  if (parent === null) return ["enterprise", "site"];
  return LEVELS.slice(LEVELS.indexOf(parent as Level) + 1);
}

/** The asset and everything under it: an asset cannot move below itself. */
export function subtreeIds(assets: readonly Asset[], id: number): Set<number> {
  const found = new Set([id]);
  let grew = true;
  while (grew) {
    grew = false;
    for (const a of assets)
      if (a.parent_id !== null && found.has(a.parent_id) && !found.has(a.id)) {
        found.add(a.id);
        grew = true;
      }
  }
  return found;
}

/** Where an asset may move: any asset at a higher level, outside its own subtree. */
export function parentChoices(assets: readonly Asset[], asset: Asset): Asset[] {
  const own = subtreeIds(assets, asset.id);
  const level = LEVELS.indexOf(asset.level as Level);
  return assets.filter((a) => !own.has(a.id) && LEVELS.indexOf(a.level as Level) < level);
}

/** "assets: 3 created, 1 changed" for an import report's counts. */
export function countText(counts: Record<string, number>): string {
  const parts = Object.entries(counts)
    .filter(([, n]) => n > 0)
    .map(([what, n]) => `${n.toLocaleString("en-GB")} ${what}`);
  return parts.join(", ") || "no change";
}

/** Reasons a history row was rejected, in words. */
export const REJECT_REASONS: Record<string, string> = {
  invalid_timestamp: "Timestamp not readable",
  timestamp_without_offset: "Timestamp without a time zone",
  unregistered_tag: "Tag not registered",
  invalid_value: "Value not a number",
  invalid_quality: "Quality not readable",
  in_future: "Timestamp in the future",
  calculated: "PMP calculates this tag",
};
