import { api } from "./client";

/** An equipment type with its roles, model templates, failure modes and data-quality rules. */
export interface EquipmentPack {
  kind: string;
  format: number;
  exported_at: string | null;
  asset_type: { code: string; name: string; description?: string };
  roles: { code: string; name: string; unit: string }[];
  templates: Record<string, unknown>[];
  failure_modes: Record<string, unknown>[];
  dq_rules: { role: string; overrides: Record<string, unknown> }[];
}

export interface PackItem {
  section: "type" | "role" | "template" | "failure_mode" | "dq_rule";
  item: string;
  action: "created" | "updated" | "unchanged" | "refused";
  problem: string | null;
  changes?: string[]; // what an update changes: "field: before → after"
  reaches?: string | null; // what the change reaches at this site
}

export interface PackReport {
  asset_type: string;
  preview: boolean;
  imported: boolean;
  items: PackItem[];
}

export function exportPack(assetType: string): Promise<EquipmentPack> {
  return api<EquipmentPack>(`/equipment-packs/${encodeURIComponent(assetType)}`);
}

export function importPack(pack: EquipmentPack, preview: boolean): Promise<PackReport> {
  return api<PackReport>("/equipment-packs", { method: "POST", body: pack, query: { preview } });
}
