import { type Asset, type Page, fetchAllPages } from "./assets";
import { api, apiUrl } from "./client";
import type { ConsequenceAnswers, Job, Tag } from "./types";

/** Registry changes and imports (SCR-13; UC-02, UC-03, FR-REG-01 to -04, FR-ING-06). */

export const LEVELS = ["enterprise", "site", "area", "unit", "equipment"] as const;
export type Level = (typeof LEVELS)[number];
export const CRITICALITIES = ["A", "B", "C"] as const;

export interface AssetIn {
  code: string;
  name: string;
  level: Level;
  parent: string | null;
  criticality: string | null;
  /** The reason for the class; the API keeps none where it is left out. */
  criticality_basis?: ConsequenceAnswers | null;
  /** Needed for another class than the consequences lead to. */
  criticality_reason?: string | null;
  asset_type: string | null;
  description: string;
}

export type AssetPatch = Partial<Omit<AssetIn, "code" | "level">>;

/** The class that these consequences lead to; null until one is given. */
export function proposeCriticality(
  answers: ConsequenceAnswers,
  signal?: AbortSignal,
): Promise<{ criticality: string | null }> {
  return api("/criticality/proposal", { query: { ...answers }, signal });
}

/** Add a piece of equipment with its tags and their roles, all or nothing. */
export function addEquipment(
  asset: AssetIn,
  tags: readonly TagIn[],
): Promise<{ asset: Asset; tags: Tag[] }> {
  return api("/equipment", { method: "POST", body: { asset, tags } });
}

export function createAsset(asset: AssetIn): Promise<Asset> {
  return api<Asset>("/assets", { method: "POST", body: asset });
}

export function changeAsset(id: number, patch: AssetPatch): Promise<Asset> {
  return api<Asset>(`/assets/${id}`, { method: "PATCH", body: patch });
}

/** Every registered tag the user may see, following the pages. */
export async function fetchAllTags(signal?: AbortSignal): Promise<Tag[]> {
  const tags: Tag[] = [];
  let cursor: string | null = null;
  do {
    const page: Page<Tag> = await api<Page<Tag>>("/tags", {
      query: { limit: 500, cursor },
      signal,
    });
    tags.push(...page.items);
    cursor = page.next_cursor;
  } while (cursor);
  return tags;
}

export interface TagIn {
  source: string;
  source_name: string;
  asset: string;
  unit: string;
  range_lo: number;
  range_hi: number;
  interval_s: number;
  description: string;
  alarm_lo?: number | null; // DCS alarm limits, in `unit`
  alarm_hi?: number | null;
  trip_lo?: number | null; // where the plant stops the equipment
  trip_hi?: number | null;
  zone_ab?: number | null; // vibration zone boundaries, in `unit`
  zone_bc?: number | null;
  zone_cd?: number | null;
  role: string | null;
}

export type TagPatch = Partial<Omit<TagIn, "source" | "source_name">> & {
  /** Needed to change the unit of a tag that models in service use; they are then asked
   * to retrain. */
  confirm_unit_change?: boolean;
  /** What the changed fields held before: refused when someone else has changed one since. */
  seen?: TagPatch;
};

export function createTag(tag: TagIn): Promise<Tag> {
  return api<Tag>("/tags", { method: "POST", body: tag });
}

export function changeTag(id: number, patch: TagPatch): Promise<Tag> {
  return api<Tag>(`/tags/${id}`, { method: "PATCH", body: patch });
}

export function removeTag(id: number): Promise<void> {
  return api<void>(`/tags/${id}`, { method: "DELETE" });
}

export interface Role {
  code: string;
  name: string;
  unit: string;
  /** What the role measures, e.g. "temperature": its tags use units of this quantity. */
  quantity: string;
}

/** A model or a symptom compares a value with an expected one, which an angle does not allow:
 *  359° is next to 1°. */
export const isAngle = (role: Pick<Role, "quantity">) => role.quantity === "angle";

export interface AssetType {
  id: number;
  code: string;
  name: string;
  description: string;
  /** ISO 14224 equipment class code. */
  iso_class: string | null;
  /** A retired type keeps its equipment; it cannot be given to new equipment. */
  retired: boolean;
  roles: Role[];
}

export function fetchAssetTypes(signal?: AbortSignal): Promise<AssetType[]> {
  return api<AssetType[]>("/asset-types", { signal });
}

export function setTypeRetired(id: number, retired: boolean): Promise<AssetType> {
  return api<AssetType>(`/asset-types/${id}/${retired ? "retire" : "restore"}`, {
    method: "POST",
  });
}

/** A role in the plant-wide catalogue, with the equipment types that use it. */
export interface CatalogueRole extends Role {
  description: string;
  retired: boolean;
  types: string[];
}

/** The equipment library's roles as CSV, for preparing tag files. */
export const ROLE_CATALOGUE_CSV = apiUrl("/roles.csv");

export function fetchRoles(signal?: AbortSignal, retired = false): Promise<CatalogueRole[]> {
  return api<CatalogueRole[]>("/roles", { query: { retired: retired || null }, signal });
}

export function setRoleRetired(code: string, retired: boolean): Promise<CatalogueRole> {
  return api<CatalogueRole>(
    `/roles/${encodeURIComponent(code)}/${retired ? "retire" : "restore"}`,
    { method: "POST" },
  );
}

export interface GatewaySource {
  code: string;
  name: string;
  description: string;
  tags: number;
}

export function fetchSources(signal?: AbortSignal): Promise<GatewaySource[]> {
  return api<GatewaySource[]>("/gateway-sources", { signal });
}

export function registerSource(source: {
  code: string;
  name: string;
  description: string;
}): Promise<GatewaySource> {
  return api<GatewaySource>("/gateway-sources", { method: "POST", body: source });
}

/** The code is what the gateway sends and never changes. */
export function changeSource(
  code: string,
  patch: { name: string; description: string },
): Promise<GatewaySource> {
  return api<GatewaySource>(`/gateway-sources/${encodeURIComponent(code)}`, {
    method: "PATCH",
    body: patch,
  });
}

/** Refused while any tag names the source. */
export function deleteSource(code: string): Promise<void> {
  return api<void>(`/gateway-sources/${encodeURIComponent(code)}`, { method: "DELETE" });
}

export interface Quantity {
  code: string;
  name: string;
  /** `takes_zones`: a tag in this unit can carry vibration zone limits. */
  units: { symbol: string; name: string; takes_zones: boolean }[];
}

/** The quantity of a role whose tags may use any unit, such as a loop's process value. */
export const ANY_QUANTITY = "any";

export function fetchUnits(signal?: AbortSignal): Promise<Quantity[]> {
  return api<Quantity[]>("/units", { signal });
}

export interface IsoCode {
  code: string;
  name: string;
  category: string;
}

export function fetchIsoReference(
  signal?: AbortSignal,
): Promise<{ equipment_classes: IsoCode[]; failure_modes: IsoCode[] }> {
  return api("/reference/iso14224", { signal });
}

export interface ImportReport {
  committed: boolean;
  dry_run: boolean;
  counts: Record<string, Record<string, number>>;
  problems: { sheet: string; line: number; column: string; message: string }[];
  /** Each stored field the import changes on records that already exist. */
  changes: {
    sheet: string;
    line: number;
    item: string;
    column: string;
    before: string;
    after: string;
  }[];
}

/** Validate (dryRun) or import registry files: CSVs named by sheet, or one workbook. */
export function importRegistry(files: readonly File[], dryRun: boolean): Promise<ImportReport> {
  const form = new FormData();
  files.forEach((f) => form.append("files", f, f.name));
  return api<ImportReport>("/tags/import", {
    method: "POST",
    body: form,
    query: { dry_run: dryRun },
  });
}

/** Stored data per tag: first and last sample and count. */
export interface Coverage {
  tag_id: number;
  first_ts: string;
  last_ts: string;
  samples: number;
  gaps: number; // gaps over an hour with no sample
}

export function fetchCoverage(signal?: AbortSignal): Promise<Coverage[]> {
  return api<Coverage[]>("/tags/coverage", { signal });
}

export function fetchTagTrend(
  tagId: number,
  start: string,
  end: string,
  points = 400,
  signal?: AbortSignal,
): Promise<{ ts: string[]; mean: number[] }> {
  return api(`/tags/${tagId}/trend`, { query: { start, end, points }, signal });
}

export interface Unmapped {
  source: string;
  source_name: string;
  first_seen: string;
  last_seen: string;
  count: number;
}

export function fetchUnmapped(signal?: AbortSignal): Promise<Unmapped[]> {
  return fetchAllPages<Unmapped>("/unmapped-tags", signal);
}

export function promoteUnmapped(tag: TagIn): Promise<Tag> {
  return api<Tag>("/unmapped-tags/promote", { method: "POST", body: tag });
}

// ------------------------------------------------------------------ history import

export interface HistoryOptions {
  source: string;
  layout: "long" | "wide" | null; // null: detected from the columns
  mode: "skip" | "overwrite";
  naive_as_utc: boolean;
  ts_column: string;
  tag_column: string;
  value_column: string;
  quality_column: string;
  delimiter: string;
  decimal: string;
  ts_format: string | null; // strftime; null: ISO 8601
  timezone: string | null; // zone of times without an offset
  profile_id: number | null; // an import profile: its aliases and unit conversions apply
}

export interface QueuedJob {
  job_id: number;
  upload_id: string;
  preview: boolean;
}

/** What a history preview or import found (the job's result). */
export interface HistoryReport {
  error?: string;
  layout: string | null;
  preview: boolean;
  rows_read: number;
  loaded: number;
  duplicates: number;
  rejected: number;
  overlap: number;
  reconciles: boolean;
  rejected_by_reason: Record<string, number>;
  unmapped_tags: Record<string, number>;
  tags_found: number;
  first_ts: string | null;
  last_ts: string | null;
  problems: { row: number; reason: string; detail: string }[];
  /** Tags that look exported with historian compression (PHI-001 §5.2), worst first. */
  compression?: { tag: string; repeat_share: number; longest_run: number }[];
  /** Only for an import from a history connection: what the system answered. */
  history?: {
    connection: string;
    tags: number;
    readings: number;
    without_value: number;
    empty_tags: string[];
    failed_tags: Record<string, string>;
  };
}

export function uploadHistory(
  file: File,
  options: HistoryOptions,
  preview: boolean,
): Promise<QueuedJob> {
  const form = new FormData();
  form.append("file", file, file.name);
  form.append("preview", String(preview));
  for (const [key, value] of Object.entries(options))
    if (value !== null && value !== "") form.append(key, String(value));
  // An empty form field cannot be told from a missing one, which means "quality".
  if (options.quality_column === "") form.append("has_quality", "false");
  return api<QueuedJob>("/ingest/backfill", { method: "POST", body: form });
}

/** Import a file that was uploaded for a preview, without sending it again. */
export function loadHistory(uploadId: string, options: HistoryOptions): Promise<QueuedJob> {
  return api<QueuedJob>(`/ingest/backfill/${uploadId}/load`, { method: "POST", body: options });
}

/** A historian, or another system with history, that an administrator set up on the server. */
export interface HistoryConnection {
  name: string;
  kind: string;
  source: string;
}

export interface FoundTag {
  name: string;
  unit: string;
  description: string;
}

export interface HistoryRequest {
  start: string;
  end: string;
  tags: string[];
  /** Seconds per average; null reads the values as recorded. */
  every_s: number | null;
  mode: "skip" | "overwrite";
  preview: boolean;
}

const connections = "/ingest/history-connections";

export function fetchHistoryConnections(signal?: AbortSignal): Promise<HistoryConnection[]> {
  return api<HistoryConnection[]>(connections, { signal });
}

export function testHistoryConnection(name: string): Promise<{ ok: boolean; message: string }> {
  return api(`${connections}/${encodeURIComponent(name)}/test`, { method: "POST" });
}

export function findHistoryTags(
  name: string,
  pattern: string,
  signal?: AbortSignal,
): Promise<FoundTag[]> {
  return api<FoundTag[]>(`${connections}/${encodeURIComponent(name)}/tags`, {
    query: { pattern },
    signal,
  });
}

export function importFromHistory(
  name: string,
  request: HistoryRequest,
): Promise<{ job_id: number; preview: boolean }> {
  return api(`${connections}/${encodeURIComponent(name)}/import`, {
    method: "POST",
    body: request,
  });
}

/** A history import that ran (previews are not listed). */
export interface ImportRun {
  job_id: number;
  filename: string | null;
  user_id: number | null;
  user?: string | null; // null: sent by a gateway
  status: "queued" | "running" | "succeeded" | "failed";
  created_at: string;
  finished_at: string | null;
  result: Partial<HistoryReport> | null;
  error: string | null;
}

export function fetchImports(signal?: AbortSignal): Promise<ImportRun[]> {
  return api<ImportRun[]>("/ingest/backfill", { signal });
}

export type { Job };
