import { ROLES } from "../../api/admin";
import type { User } from "../../api/auth";
import { can } from "../../app/permissions";
import type { AuditEntry } from "../../api/types";
import { toNumber } from "../../app/numbers";

/** ARC §9.2: users, keys, retention and the audit log are for Administrators. */
export function isAdministrator(user: User | null | undefined): boolean {
  return can(user, "administration");
}

/** Data-quality rules and models: Model Engineers and Administrators. */
export function isModelEngineer(user: User | null | undefined): boolean {
  return can(user, "models");
}

export function roleLabel(role: string): string {
  return ROLES.find((r) => r.value === role)?.label ?? role;
}

export const MIN_USERNAME = 3;
export const MIN_PASSWORD = 12;
export const MAX_PASSWORD = 128;

/** A blank address is allowed: no e-mail is then sent. */
export function emailProblems(email: string): string[] {
  return /^$|^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email.trim()) ? [] : ["Enter a valid e-mail address"];
}

/** The server's password rules (decision 5.1), checked before sending. */
export function passwordProblems(username: string, password: string): string[] {
  const problems: string[] = [];
  if (password.length < MIN_PASSWORD)
    problems.push(`The password needs at least ${MIN_PASSWORD} characters`);
  if (password.length > MAX_PASSWORD)
    problems.push(`The password may have at most ${MAX_PASSWORD} characters`);
  if (username.trim() && password.toLowerCase().includes(username.trim().toLowerCase()))
    problems.push("The password may not contain the username");
  return problems;
}

// ------------------------------------------------------------------ data quality

export interface RuleParam {
  name: string;
  label: string;
  kind: "switch" | "number";
  unit?: string;
}

/**
 * The UCS §6.1 rule parameters, in the order an engineer reads them. The stale, out-of-range
 * and spike checks are always on (PHI-001 §15): only their thresholds are set here.
 */
export const RULE_PARAMS: readonly RuleParam[] = [
  {
    name: "stale_factor",
    label: "Stale after",
    kind: "number",
    unit: "× the tag's interval without a sample",
  },
  { name: "flatline", label: "Flatline check", kind: "switch" },
  { name: "flatline_window", label: "Flatline window", kind: "number", unit: "samples" },
  {
    name: "flatline_std_pct",
    label: "Flatline below",
    kind: "number",
    unit: "% of range, spread over the window",
  },
  {
    name: "flatline_guard_pct",
    label: "No flatline check below",
    kind: "number",
    unit: "% of range, spread in training",
  },
  { name: "flatline_used", label: "Keep flatlined sensors in scoring", kind: "switch" },
  { name: "spike_pct", label: "Spike above", kind: "number", unit: "% of range per sample" },
  { name: "uncertain_quality", label: "Flag Uncertain quality", kind: "switch" },
];

/** A form value per parameter: "" inherits; otherwise this scope's override. */
export type RuleForm = Record<string, string>;

export function ruleForm(overrides: Record<string, unknown>): RuleForm {
  return Object.fromEntries(
    RULE_PARAMS.map((p) => {
      const v = overrides[p.name];
      return [p.name, typeof v === "number" || typeof v === "boolean" ? String(v) : ""];
    }),
  );
}

export function overridesOf(form: RuleForm): Record<string, number | boolean> {
  const out: Record<string, number | boolean> = {};
  for (const p of RULE_PARAMS) {
    const v = form[p.name] ?? "";
    if (v === "") continue;
    out[p.name] = p.kind === "switch" ? v === "true" : toNumber(String(v));
  }
  return out;
}

export function ruleProblems(form: RuleForm): string[] {
  return RULE_PARAMS.filter((p) => p.kind === "number" && form[p.name] !== "")
    .filter((p) => !(toNumber(String(form[p.name])) > 0))
    .map((p) => `${p.label} must be a number above 0`);
}

export const RULE_LABELS: Record<string, string> = {
  bad_quality: "Bad source quality",
  stale: "Stale",
  manual_exclusion: "Manual exclusion",
  out_of_range: "Out of range",
  flatline: "Flatline",
  spike: "Spike",
  uncertain_quality: "Uncertain quality",
  override: "Overridden to Good",
};

// ------------------------------------------------------------------ audit

/** What changed: the fields whose value differs between before and after. */
export function changedFields(entry: AuditEntry): string[] {
  const before = entry.before ?? {};
  const after = entry.after ?? {};
  return [...new Set([...Object.keys(before), ...Object.keys(after)])].filter(
    (k) => JSON.stringify(before[k]) !== JSON.stringify(after[k]),
  );
}

/** The gateway sources an ingest key may send for; null: all. */
export type KeySources = string[] | null;

export function sourcesText(sources: KeySources): string {
  return sources === null ? "All sources" : sources.join(", ");
}
