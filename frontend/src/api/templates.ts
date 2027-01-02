import { api } from "./client";

/** An asset-type model template (UC-07): a model definition written with roles. */
export interface ModelTemplate {
  id: number;
  asset_type: string;
  name: string;
  model_name: string;
  description: string;
  definition: Record<string, unknown>;
  required_roles: string[];
  optional_roles: string[];
  updated_at: string;
  updated_by: number | null;
}

/** What applying (or previewing) did for one asset. */
export interface TemplateResult {
  asset: string;
  outcome: "ready" | "created" | "skipped";
  reason: string | null;
  tags: Record<string, string>; // role -> tag
  missing_required: string[];
  missing_optional: string[]; // gaps: left out of the model
  model_id: number | null;
  version_id: number | null;
  job_id: number | null;
}

export function fetchTemplates(
  assetType: string | null,
  signal?: AbortSignal,
): Promise<ModelTemplate[]> {
  return api<ModelTemplate[]>("/model-templates", { query: { asset_type: assetType }, signal });
}

export function applyTemplate(
  id: number,
  assets: string[],
  preview: boolean,
  confirmHealthy = false,
): Promise<TemplateResult[]> {
  return api<TemplateResult[]>(`/model-templates/${id}/apply`, {
    method: "POST",
    body: { assets, preview, confirm_healthy: confirmHealthy },
  });
}

export interface TemplateIn {
  asset_type: string;
  name: string;
  model_name: string;
  description: string;
  definition: Record<string, unknown>;
}

/** A new template, refused when the type has one of that name. */
export function createTemplate(template: TemplateIn): Promise<ModelTemplate> {
  return api<ModelTemplate>("/model-templates", { method: "POST", body: template });
}

/** `seen`: `updated_at` of the template the change began from; refused when saved since. */
export function saveTemplate(template: TemplateIn & { seen?: string }): Promise<ModelTemplate> {
  return api<ModelTemplate>("/model-templates", { method: "PUT", body: template });
}

export function deleteTemplate(id: number): Promise<void> {
  return api<void>(`/model-templates/${id}`, { method: "DELETE" });
}

/** A template proposed from a model version, with what could not be carried over. */
export interface TemplateDraft {
  asset_type: string;
  model_name: string;
  definition: Record<string, unknown>;
  notes: string[];
}

export function fetchTemplateDraft(
  versionId: number,
  signal?: AbortSignal,
): Promise<TemplateDraft> {
  return api<TemplateDraft>(`/versions/${versionId}/template-draft`, { signal });
}
