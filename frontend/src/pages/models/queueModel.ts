import type { ModelSummary } from "../../api/types";

const ORDER = ["requested", "approved", "none"] as const;
type Step = (typeof ORDER)[number];

/** Validated versions that are not in service, those a second engineer must approve first. */
export function waiting(models: readonly ModelSummary[]): { model: ModelSummary; step: Step }[] {
  return models
    .filter((m) => m.latest.status === "Validated" && m.latest.id !== m.in_service?.id)
    .map((model) => ({ model, step: model.approval ?? ("approved" as const) }))
    .sort((a, b) => ORDER.indexOf(a.step) - ORDER.indexOf(b.step));
}
