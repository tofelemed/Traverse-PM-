import { api } from "./client";

/** NAMUR NE 107, and Unknown where the state cannot be confirmed. */
export type InstrumentStatus =
  | "Good"
  | "Failure"
  | "Function check"
  | "Out of specification"
  | "Maintenance required"
  | "Unknown";

/** What the control loop performance application concluded about one window. */
export interface LoopResult {
  window_start: string;
  window_end: string;
  recalculated: boolean;
  diagnosis: string;
  severity: string;
  confidence: number;
  grade: "ACCEPTABLE" | "NO_FAULT_LIMITED" | "SYMPTOM_ONLY" | "FINDING" | "NOT_ASSESSABLE";
  control_mode: "AUTO" | "MANUAL" | "MIXED" | null;
  stiction_state: string | null; // null: the window was not judged
  stiction_score: number | null;
  recommendation: string;
  figures: Record<string, number | null>; // null: not evaluated, never 0
  limits: string[];
}

export interface Loop {
  site: string;
  loop_id: string;
  valve_id: string | null;
  stale: boolean;
  results: LoopResult[];
}

export interface InstrumentCondition {
  status: InstrumentStatus;
  source: string;
  code: string;
  message: string;
  cause: string;
  remedy: string;
  measurement_impact: string;
  severity: number | null;
  confidence_pct: number | null;
  started_at: string;
  ended_at: string | null;
}

export interface Instrument {
  site: string;
  device_id: string;
  tag_name: string | null;
  status: InstrumentStatus;
  last_known: InstrumentStatus;
  why_unknown: string | null;
  verified_at: string;
  changes_only: boolean;
  loops: { loop_id: string; signal_role: string }[];
  conditions: InstrumentCondition[];
}

export interface AssetLoops {
  loops: Loop[];
  instruments: Instrument[];
}

export interface LoopChoices {
  loops: {
    site: string;
    loop_id: string;
    valve_id: string | null;
    linked: boolean;
    suggested: boolean;
  }[];
  instruments: {
    site: string;
    device_id: string;
    tag_name: string | null;
    linked: boolean;
    suggested: boolean;
  }[];
}

export interface LoopLinks {
  loops: { site: string; loop_id: string }[];
  instruments: { site: string; device_id: string }[];
}

export function fetchAssetLoops(id: number, days: number, signal?: AbortSignal) {
  return api<AssetLoops>(`/assets/${id}/loops`, { query: { days }, signal });
}

export function fetchLoopChoices(id: number, signal?: AbortSignal) {
  return api<LoopChoices>(`/assets/${id}/loops/choices`, { signal });
}

export function linkLoops(id: number, links: LoopLinks) {
  return api<AssetLoops>(`/assets/${id}/loops`, { method: "PUT", body: links });
}
