import type { Task, WorkDetails } from "../api/diagnostics";

export const DOERS = ["Operator", "Maintenance", "Engineering"] as const;
/** What the equipment must be doing while the work is done. */
export const MACHINE_STATES = ["Running", "Stopped", "Either"] as const;

export const NO_DETAILS: WorkDetails = { by: null, needs: null, parts: null, hours: null };

/** "Maintenance, stopped, 4 h": what is known of a task or action, without its parts. */
export function workText(d: WorkDetails): string {
  return [
    d.by,
    d.needs && (d.needs === "Either" ? "running or stopped" : d.needs.toLowerCase()),
    d.hours !== null && `${d.hours} h`,
  ]
    .filter(Boolean)
    .join(", ")
    .replace(/^./, (first) => first.toUpperCase());
}

/** The same with the parts: "Maintenance, stopped. Parts: bearings". */
export const taskText = (t: Task): string =>
  [workText(t), t.parts && `Parts: ${t.parts.charAt(0).toLowerCase()}${t.parts.slice(1)}`]
    .filter(Boolean)
    .join(". ");
