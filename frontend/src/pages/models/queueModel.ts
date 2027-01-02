import type { ApprovalRequest, ModelSummary, VersionSummary } from "../../api/types";

const ORDER = ["limits", "requested", "approved", "none"] as const;
export type Step = (typeof ORDER)[number];

export interface Waiting {
  model: ModelSummary;
  version: VersionSummary;
  step: Step;
  request?: ApprovalRequest | null;
}

/** What waits for a decision: new limits for a version in service, then Validated versions
 * that are not in service, those a second engineer must approve first. */
export function waiting(models: readonly ModelSummary[]): Waiting[] {
  const limits = models
    .filter((m) => m.limits_requested && m.in_service)
    .map((model) => ({
      model,
      version: model.in_service!,
      step: "limits" as const,
      request: model.limits_request,
    }));
  const versions = models
    .filter((m) => m.latest.status === "Validated" && m.latest.id !== m.in_service?.id)
    .map((model) => ({
      model,
      version: model.latest,
      step: model.approval ?? "approved",
      request: model.approval_request,
    }));
  return [...limits, ...versions].sort((a, b) => ORDER.indexOf(a.step) - ORDER.indexOf(b.step));
}
