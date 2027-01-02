import { api, apiUrl } from "./client";

export type Direction = "up" | "down" | "any";
/** What it means for the mode when the symptom is not measured: less certain, not judged, or
 *  nothing. */
export type Need = "usual" | "key" | "extra";

export interface SymptomDef {
  role: string;
  direction: Direction;
  weight: number;
  need: Need;
}

/** Who does a task or an action, and what it takes; null where it is not known. */
export interface WorkDetails {
  by: string | null;
  /** What the equipment must be: Running, Stopped or Either. */
  needs: string | null;
  parts: string | null;
  hours: number | null;
}

/** A recommended task of a failure mode. */
export interface Task extends WorkDetails {
  description: string;
}

/** One version of a failure mode (UC-16, SCR-12). */
export interface FailureMode {
  id: number;
  asset_type: string;
  code: string;
  version: number;
  name: string;
  iso_code: string | null;
  description: string;
  symptoms: SymptomDef[];
  tasks: Task[];
  comment: string;
  updated_at: string;
  updated_by: number | null;
  updated_by_name?: string | null; // in the list of versions
  retired_at: string | null;
  // Evidence from closed cases (PHI-001 §13.2).
  confirmed_cases?: number;
  acted_before_failure?: number;
  median_lead_h?: number | null;
  lead_days?: number | null; // this plant's days for the parts and crew of the repair
  pf_cases?: number; // cases that show the time from the first deviation to the failure
  pf_median_h?: number | null;
  pf_shortest_h?: number | null;
}

export interface FailureModeIn {
  asset_type: string;
  code: string;
  name: string;
  iso_code: string | null;
  description: string;
  symptoms: SymptomDef[];
  tasks: Task[];
  comment: string;
}

export interface SymptomMatch {
  role: string;
  direction: Direction;
  weight: number;
  tag_id: number | null;
  source_name: string | null;
  z: number | null;
  z_ref: number | null;
  g: number | null;
  result: "match" | "partial" | "no match" | "not evaluated";
}

export interface ModeMatch {
  mode: FailureMode;
  score: number | null; // 0 to 100: a relative match, not a probability
  insufficient_evidence: boolean;
  supported: boolean; // a symptom is past 3 sigma in the expected direction
  explained: number; // 0 to 1: share of the equipment's deviation the mode accounts for
  evaluated_weight: number;
  total_weight: number;
  symptoms: SymptomMatch[];
  trend: { ts: string; score: number | null }[];
}

/** The one failure mode every page names, by the server's rule (FR-DIA-02). */
export interface LikelyCause {
  mode_id: number;
  name: string;
  confirmed: boolean; // false: under half of its symptoms are measured
  not_measured: string[]; // roles
  explains_largest: boolean; // false: the largest deviation has another cause
  equally_likely?: string[]; // other modes the same readings support just as well
}

export interface Diagnosis {
  model_id: number;
  asset_code: string;
  asset_type: string | null;
  version_id: number | null;
  at: string | null;
  note: string;
  cause: LikelyCause | null; // null: no clear match
  largest: { tag_id: number | null; source_name: string | null; z: number } | null;
  modes: ModeMatch[];
}

export function fetchDiagnosis(
  modelId: number,
  at: string | null,
  signal?: AbortSignal,
): Promise<Diagnosis> {
  return api<Diagnosis>(`/models/${modelId}/diagnostics`, { query: { at }, signal });
}

export function fetchLibrary(
  assetType: string | null,
  includeRetired: boolean,
  signal?: AbortSignal,
): Promise<FailureMode[]> {
  return api<FailureMode[]>("/library", {
    query: { asset_type: assetType, include_retired: includeRetired || null },
    signal,
  });
}

interface NotMeasured {
  role: string;
  name: string;
  source_name: string | null;
}

/** What a choice of an equipment's sensors can detect, per failure mode of its type. */
export interface Coverage {
  asset_type: string | null;
  modes: {
    mode_id: number;
    name: string;
    detection: "confirmed" | "possible" | "none";
    measured: number; // 0 to 1: share of the symptoms' weight
    not_measured: NotMeasured[];
    extras: NotMeasured[]; // without these it is as certain; with them it is sharper
    same_as: string[];
  }[];
}

export function fetchCoverage(
  asset: string,
  tagIds: readonly number[],
  signal?: AbortSignal,
): Promise<Coverage> {
  return api<Coverage>("/library/coverage", { query: { asset, tag_id: tagIds }, signal });
}

/** How long the parts and crew of a mode's repair take; null: not known. */
export function saveLeadTime(id: number, days: number | null): Promise<FailureMode> {
  return api<FailureMode>(`/library/${id}/lead-time`, { method: "PUT", body: { days } });
}

export function fetchModeVersions(id: number, signal?: AbortSignal): Promise<FailureMode[]> {
  return api<FailureMode[]>(`/library/${id}/versions`, { signal });
}

/** A new mode, refused when the type has one of that name. */
export function createMode(body: FailureModeIn): Promise<FailureMode> {
  return api<FailureMode>("/library", { method: "POST", body });
}

/** `seen`: the version the change began from; refused when there is a later one. */
export function saveMode(body: FailureModeIn & { seen?: number }): Promise<FailureMode> {
  return api<FailureMode>("/library", { method: "PUT", body });
}

export function retireMode(id: number): Promise<FailureMode> {
  return api<FailureMode>(`/library/${id}/retire`, { method: "POST" });
}

/** A failure-mode library file: every current mode, or one type's, as JSON (UC-16). */
export function libraryFileUrl(assetType?: string): string {
  return apiUrl("/library.json", { asset_type: assetType ?? null });
}

export interface LibraryImportReport {
  preview: boolean;
  /** True when the file was saved: only when no mode was refused. */
  imported: boolean;
  items: {
    asset_type: string;
    code: string;
    action: "created" | "updated" | "unchanged" | "refused";
    problem: string | null;
  }[];
}

/** Check (preview) or import a library file, all or nothing. */
export function importLibrary(file: unknown, preview: boolean): Promise<LibraryImportReport> {
  return api<LibraryImportReport>("/library/import", {
    method: "POST",
    body: file,
    query: { preview },
  });
}
