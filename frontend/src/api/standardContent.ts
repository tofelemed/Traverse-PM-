import { api } from "./client";

export interface ContentKey {
  kind: "failure_mode" | "template";
  asset_type: string;
  code: string;
}

/** An item of the release's standard content against the plant's copy of it. */
export interface ContentItem extends ContentKey {
  name: string;
  state: "new" | "update" | "changed" | "own" | "current";
  changes: string[]; // what taking it over changes here: "field: before → after"
}

export interface StandardContent {
  release: string;
  items: ContentItem[];
}

export function fetchStandardContent(signal?: AbortSignal): Promise<StandardContent> {
  return api<StandardContent>("/standard-content", { signal });
}

export function decideStandardContent(
  decision: "take_over" | "keep_own",
  items: ContentItem[],
): Promise<StandardContent> {
  const keys = items.map(({ kind, asset_type, code }) => ({ kind, asset_type, code }));
  return api<StandardContent>("/standard-content", {
    method: "POST",
    body: { decision, items: keys },
  });
}
