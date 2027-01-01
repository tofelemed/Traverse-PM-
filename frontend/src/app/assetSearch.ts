import type { Asset } from "../api/assets";
import type { CaseSummary } from "../api/cases";
import type { Alert, Tag } from "../api/types";
import { nameBeside } from "./format";
import { plainDescription, shortTag } from "./words";

const MAX_RESULTS = 8;
const MAX_TAGS = 4;

/** One line of the search results: what it is called, what it is, and where it opens. */
export interface Hit {
  key: string;
  code: string;
  text: string;
  to: string;
}

/** Where an asset opens: equipment on its analysis screen (L3), anything above it on the
 * area/unit view (L2). */
export function assetPath(asset: Asset): string {
  return asset.level === "equipment" ? `/assets/${asset.id}` : `/units/${asset.id}`;
}

/** Lower case, "CO₂" as "co2" and accents dropped: what a keyboard can type. */
const fold = (text: string) =>
  text
    .normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase();

/** K-101 is also typed K101; a tag is written K101.TI1012.PV, TI-1012 or TI 1012. */
const compact = (text: string) => fold(text).replace(/[\s.\-_/]/g, "");

export function matchAssets(assets: readonly Asset[], text: string): Asset[] {
  const needle = fold(text.trim());
  const typed = compact(text);
  if (!typed) return [];
  const scored = assets
    .map((asset) => {
      const code = compact(asset.code);
      const rank = code.startsWith(typed)
        ? 0
        : code.includes(typed)
          ? 1
          : fold(asset.name).includes(needle)
            ? 2
            : 3;
      return { asset, rank };
    })
    .filter((x) => x.rank < 3);
  scored.sort((a, b) => a.rank - b.rank || a.asset.code.localeCompare(b.asset.code));
  return scored.slice(0, MAX_RESULTS).map((x) => x.asset);
}

/** Tags by name first, then by description. */
export function matchTags(tags: readonly Tag[], text: string): Tag[] {
  const needle = fold(text.trim());
  const name = compact(text);
  if (name.length < 2) return [];
  const byName = tags.filter((t) => compact(t.source_name).includes(name));
  const described = tags.filter((t) => !byName.includes(t) && fold(t.description).includes(needle));
  return [...byName, ...described];
}

/** The number in "A-49" or "a49"; null for anything else. */
export function alertNumber(text: string): number | null {
  const m = /^a-?(\d{1,9})$/i.exec(text.trim());
  return m ? Number(m[1]) : null;
}

/** What the field offers, records first when their number was typed. Tags take the places
 * that equipment leaves, and at least some when both match. */
export function searchHits(found: {
  assets: Asset[];
  tags: Tag[];
  cases: CaseSummary[];
  alert: Alert | undefined;
}): Hit[] {
  const records: Hit[] = [
    ...(found.alert
      ? [
          {
            key: `alert-${found.alert.id}`,
            code: `A-${found.alert.id}`,
            text: `${found.alert.severity} on ${found.alert.asset_code}`,
            to: `/alerts?alert=${found.alert.id}`,
          },
        ]
      : []),
    ...found.cases.map((c) => ({
      key: `case-${c.id}`,
      code: c.number,
      text: c.title,
      to: `/cases/${c.id}`,
    })),
  ];
  const tags = found.tags.map((t) => ({
    key: `tag-${t.id}`,
    code: shortTag(t.source_name),
    text: [plainDescription(t.source_name, t.description), t.asset_code].filter(Boolean).join(", "),
    to: `/assets/${t.asset_id}?tab=sensors`,
  }));
  const kept = Math.max(0, MAX_RESULTS - records.length - Math.min(tags.length, MAX_TAGS));
  const assets = found.assets.slice(0, kept).map((a) => ({
    key: `asset-${a.id}`,
    code: a.code,
    text: nameBeside(a.code, a.name) ?? "",
    to: assetPath(a),
  }));
  return [...assets, ...records, ...tags].slice(0, MAX_RESULTS);
}
