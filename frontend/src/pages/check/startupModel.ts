import type { ModelDetail } from "../../api/types";

/** How many starts the version learnt from, and how many it needs for a start-up range. */
export function startsLearnt(
  metrics: Record<string, unknown> | null | undefined,
): { starts: number; needed: number } | null {
  const found = metrics?.startup as { starts?: unknown; needed?: unknown } | undefined;
  return typeof found?.starts === "number" && typeof found.needed === "number"
    ? { starts: found.starts, needed: found.needed }
    : null;
}

/** Whether the version in service can compare a start with earlier ones. */
export function hasStartupRange(model: ModelDetail | undefined): boolean {
  const version = model?.versions.find((v) => v.id === (model.in_service ?? model.latest).id);
  const learnt = startsLearnt(version?.metrics);
  return !!learnt && learnt.starts >= learnt.needed;
}
