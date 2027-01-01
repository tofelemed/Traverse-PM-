import { api } from "./client";
import type { AssetDetail, AssetNode, CriticalityBasis, Tag } from "./types";

export interface Asset {
  id: number;
  code: string;
  name: string;
  level: string;
  parent_id: number | null;
  criticality: string | null;
  criticality_basis: CriticalityBasis | null;
  asset_type: string | null;
  description: string;
}

export interface Page<T> {
  items: T[];
  next_cursor: string | null;
}

/** Every item of a cursor-paged list, following the pages. */
export async function fetchAllPages<T>(
  path: string,
  signal?: AbortSignal,
  query: Record<string, string | number | boolean | null> = {},
): Promise<T[]> {
  const items: T[] = [];
  let cursor: string | null = null;
  do {
    const page: Page<T> = await api<Page<T>>(path, {
      query: { ...query, limit: 500, cursor },
      signal,
    });
    items.push(...page.items);
    cursor = page.next_cursor;
  } while (cursor);
  return items;
}

/** Every asset the user may see (flat, hierarchy order). */
export function fetchAllAssets(signal?: AbortSignal): Promise<Asset[]> {
  return fetchAllPages<Asset>("/assets", signal);
}

/** The hierarchy with the health roll-up and open-alert counts (SCR-01). */
export function fetchAssetTree(signal?: AbortSignal): Promise<AssetNode[]> {
  return api<AssetNode[]>("/assets", { query: { tree: true }, signal });
}

/** One asset with its breadcrumb and its subtree's health. */
export function fetchAsset(id: number, signal?: AbortSignal): Promise<AssetDetail> {
  return api<AssetDetail>(`/assets/${id}`, { signal });
}

/** Machines of one type over the same steps; every list belongs to `ts`. */
export interface Comparison {
  step_s: number;
  ts: string[];
  role: string | null;
  unit: string;
  measurements: { role: string; name: string; unit: string }[];
  /** The machine asked for first. Null values: not scored, not measured or not running. */
  machines: {
    asset_id: number;
    code: string;
    name: string;
    tag: string | null;
    health: (number | null)[];
    values: (number | null)[];
  }[];
}

export function fetchComparison(
  id: number,
  others: readonly number[],
  role: string | null,
  from: Date,
  to: Date,
  signal?: AbortSignal,
): Promise<Comparison> {
  return api<Comparison>(`/assets/${id}/comparison`, {
    query: { with: others, role, from: from.toISOString(), to: to.toISOString(), px: 400 },
    signal,
  });
}

/** The asset's registered tags (one page of up to 500 is plenty for one asset). */
export async function fetchAssetTags(asset: string, signal?: AbortSignal): Promise<Tag[]> {
  const page = await api<Page<Tag>>("/tags", { query: { asset, limit: 500 }, signal });
  return page.items;
}
