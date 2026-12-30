import { api } from "./client";

/** How a history file is read: columns, separator, decimal mark, time format and zone. */
export interface ReadSettings {
  layout: "long" | "wide" | null; // null: detected from the columns
  ts_column: string;
  tag_column: string;
  value_column: string;
  quality_column: string;
  delimiter: string;
  decimal: string;
  ts_format: string | null; // strftime; null: ISO 8601
  timezone: string | null; // zone of times without an offset; null: an offset is required
}

/** A unit rule for one registry tag: the file's unit, or a custom scale and offset. */
export type UnitRule = { from_unit: string } | { scale: number; offset: number };

export interface ProfileIn {
  name: string;
  description: string;
  source: string;
  settings: ReadSettings;
  aliases: Record<string, string>; // name in the file -> registry tag name
  units: Record<string, UnitRule>; // registry tag name -> rule
}

export interface ImportProfile extends ProfileIn {
  id: number;
  updated_at: string;
  updated_by: number | null;
}

export function fetchProfiles(signal?: AbortSignal): Promise<ImportProfile[]> {
  return api<ImportProfile[]>("/import-profiles", { signal });
}

export function fetchUnits(signal?: AbortSignal): Promise<string[]> {
  return api<string[]>("/import-profiles/units", { signal });
}

export function saveProfile(profile: ProfileIn, id: number | null): Promise<ImportProfile> {
  return id === null
    ? api<ImportProfile>("/import-profiles", { method: "POST", body: profile })
    : api<ImportProfile>(`/import-profiles/${id}`, { method: "PUT", body: profile });
}

export function deleteProfile(id: number): Promise<void> {
  return api<void>(`/import-profiles/${id}`, { method: "DELETE" });
}
