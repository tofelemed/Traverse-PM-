/** Plain-language labels and tones for states shown across the screens. */
import type { AlertCondition, Judgement } from "../api/types";
import type { ToneName } from "../components/ui";
import { formatDateTime, formatDay, formatTime } from "./format";

export const ALERT_STATE: Record<string, { label: string; tone: ToneName }> = {
  "Active-Unacknowledged": { label: "Unacknowledged", tone: "warning" },
  "Active-Acknowledged": { label: "Acknowledged", tone: "info" },
  "RTN-Unacknowledged": { label: "Returned, unacknowledged", tone: "warning" },
  Shelved: { label: "Shelved", tone: "neutral" },
  "Out of service": { label: "Out of service", tone: "unknown" },
  Normal: { label: "Closed", tone: "neutral" },
};

export function alertState(state: string): { label: string; tone: ToneName } {
  return ALERT_STATE[state] ?? { label: state, tone: "neutral" };
}

export const CASE_STATUS_TONE: Record<string, ToneName> = {
  Open: "info",
  Investigating: "info",
  "Action required": "warning",
  Monitoring: "info",
  Closed: "success",
  Cancelled: "neutral",
};

/** A closed case is green only when it closed as a true finding; any other outcome is neutral. */
export function caseStatusTone(status: string, outcome: string | null | undefined): ToneName {
  if (status === "Closed") return outcome === "true_finding" ? "success" : "neutral";
  return CASE_STATUS_TONE[status] ?? "neutral";
}

/** Equipment without a criticality is ranked as C, the lowest: a blank would hide it. */
export const UNCLASSIFIED = "Not classified";

export const JUDGEMENT_LABEL: Record<Judgement, string> = {
  real: "Real problem",
  false: "False alert",
  sensor_issue: "Sensor issue",
  known_condition: "Known condition",
  outage: "Stop, start or maintenance",
};

export const OUTCOME_LABEL: Record<string, string> = {
  true_finding: "True finding",
  false_alert: "False alert",
  sensor_issue: "Sensor issue",
  known_condition: "Known condition",
};

export const NE107_CODE: Record<string, { code: string; cls: string; tone: ToneName }> = {
  Failure: { code: "F", cls: "d-f", tone: "danger" },
  "Function check": { code: "C", cls: "d-c", tone: "info" },
  "Out of specification": { code: "S", cls: "d-s", tone: "warning" },
  "Maintenance required": { code: "M", cls: "d-m", tone: "warning" },
  Good: { code: "", cls: "", tone: "success" },
};

/** "Zone D" within a sentence: "zone D". */
export const lowerFirst = (text: string) => text.charAt(0).toLowerCase() + text.slice(1);
export const upperFirst = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);

/** "Deviation above alert limit" for a DI alert, "TI-1012 residual above warning limit" for a
 * sensor, "VI-1012 zone D, above 7.1 mm/s" when a limit beside the model raised it. */
export function alertText(a: {
  kind: "di" | "sensor";
  tag: string | null;
  severity: string;
  condition_active: boolean;
  conditions?: AlertCondition[];
}): string {
  const worst = a.conditions?.[0];
  if (worst && worst.source !== "model")
    return `${shortTag(a.tag ?? "")} ${a.condition_active ? lowerFirst(worst.text) : "returned to normal"}`;
  const limit = a.severity === "Alert" ? "alert" : "warning";
  const what = a.kind === "di" ? "Deviation" : `${shortTag(a.tag ?? "")} residual`;
  return a.condition_active
    ? `${what} above ${limit} limit`
    : `${what} returned below ${limit} limit`;
}

/** "TI-1012" from source name "K101.TI1012.PV". */
export function shortTag(source: string): string {
  const tag = source.replace(/^[^.]+\./, "").replace(/\.PV$/, "");
  return tag.replace(/^([A-Z]+)(\d)/, "$1-$2");
}

/** A tag's description without the tag repeated at its start ("Motor current"). */
export function plainDescription(source: string, description: string | null | undefined): string {
  if (!description) return "";
  const tag = shortTag(source);
  return description.replace(new RegExp(`^(${tag}|${tag.replace("-", "")})\\s*[-:,]?\\s*`), "");
}

/** "Bearing wear", or "Bearing wear or misalignment" when the readings fit both as well. */
export function causeName(cause: { name: string; equally_likely?: string[] }): string {
  return [cause.name, ...(cause.equally_likely ?? []).map((n) => n.toLowerCase())].join(" or ");
}

/** "Settling until 14:00", with the day when that is not today. */
export function settlingText(until: string, now = new Date()): string {
  const at = new Date(until);
  return `Settling until ${formatDay(at) === formatDay(now) ? formatTime(at) : formatDateTime(at)}`;
}

/** "Required sensor not usable" from "Insufficient data: Required sensor not usable: X". */
export function plainReason(reason: string | null | undefined): string {
  if (!reason) return "Data check needed";
  const text = reason.replace(/^(Insufficient data|Not in operating mode):\s*/i, "");
  if (text.startsWith("Coverage")) return "Too few usable sensors";
  return text.split(":")[0] ?? text;
}

/** "9 running hours": completed hours, so 23.9 does not read as the 24 that are asked for. */
export function runningHours(h: number): string {
  if (h < 1) return "less than 1 running hour";
  return `${Math.floor(h)} running hour${Math.floor(h) === 1 ? "" : "s"}`;
}
