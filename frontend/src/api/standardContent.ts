import { api } from "./client";
import type { Direction, Need, WorkDetails } from "./diagnostics";

export interface ContentKey {
  kind: "failure_mode" | "template";
  asset_type: string;
  code: string;
}

interface Item extends ContentKey {
  name: string;
  state: "new" | "update" | "changed" | "own" | "current";
}

interface ModeItem extends Item {
  kind: "failure_mode";
  standard: ModeBody;
  plant: ModeBody | null; // null: not there, or retired
}

interface TemplateItem extends Item {
  kind: "template";
  standard: TemplateBody;
  plant: TemplateBody | null;
}

/** A failure mode without what the plant adds: no default is written out. */
export interface ModeBody {
  name: string;
  iso_code?: string | null;
  description: string;
  symptoms: { role: string; direction: Direction; weight: number; need?: Need }[];
  tasks: ({ description: string } & Partial<WorkDetails>)[];
}

export interface TemplateBody {
  model_name: string;
  description: string;
  definition: {
    algorithm?: string;
    params?: Record<string, unknown>;
    sensors?: { role: string; required?: boolean }[];
    training_periods?: { start: string; end: string }[];
    validation_period?: { start: string; end: string };
    mode_filters?: string[];
    alert_rules?: {
      di?: { warning?: number; alert?: number };
      sensors?: { role: string; warning?: number; alert?: number }[];
    };
  };
}

/** An item of the release's standard content, and the plant's copy of it. */
export type ContentItem = ModeItem | TemplateItem;

export interface StandardContent {
  release: string;
  items: ContentItem[];
}

export function fetchStandardContent(signal?: AbortSignal): Promise<StandardContent> {
  return api<StandardContent>("/standard-content", { signal });
}

export function decideStandardContent(
  decision: "take_over" | "keep_own",
  items: ContentKey[],
): Promise<StandardContent> {
  const keys = items.map(({ kind, asset_type, code }) => ({ kind, asset_type, code }));
  return api<StandardContent>("/standard-content", {
    method: "POST",
    body: { decision, items: keys },
  });
}
