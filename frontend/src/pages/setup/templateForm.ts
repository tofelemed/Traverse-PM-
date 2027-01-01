/** The model template editor's form: read from a definition, checked, written back. */
import type { AssetType } from "../../api/registry";
import { toNumber } from "../../app/numbers";

export type Use = "off" | "optional" | "required";

export interface Period {
  start: string; // days before the template is applied
  end: string;
}

export interface Limits {
  warning: string;
  alert: string;
}

export interface TemplateForm {
  name: string;
  model_name: string;
  description: string;
  use: Record<string, Use>;
  training: Period[];
  validation: Period;
  filters: string;
  di: Limits;
  sensorRules: Record<string, Limits & { on: boolean }>;
}

interface Definition {
  sensors?: { role: string; required?: boolean }[];
  training_periods?: { start: string; end: string }[];
  validation_period?: { start: string; end: string };
  mode_filters?: string[];
  alert_rules?: {
    di?: { warning: number; alert: number };
    sensors?: { role: string; warning?: number; alert?: number }[];
  };
  [key: string]: unknown;
}

const SENSOR_DEFAULT = { warning: "3", alert: "5" };

/** "-90d" as "90"; anything else (an absolute time) as empty, to be entered again. */
function days(value: string | undefined): string {
  const m = /^-(\d+)d$/.exec(value?.trim() ?? "");
  return m ? m[1]! : "";
}

function period(p: { start: string; end: string } | undefined): Period {
  return { start: days(p?.start), end: days(p?.end) };
}

/** The form for a template definition (a saved template, a draft from a model, or none). */
export function formFrom(
  type: AssetType,
  definition: Record<string, unknown> | null,
  names: { name: string; model_name: string; description: string },
): TemplateForm {
  const d = (definition ?? {}) as Definition;
  const use: Record<string, Use> = {};
  for (const r of type.roles) use[r.code] = "off";
  for (const s of d.sensors ?? []) use[s.role] = s.required ? "required" : "optional";
  const sensorRules: TemplateForm["sensorRules"] = {};
  for (const r of type.roles) sensorRules[r.code] = { on: false, ...SENSOR_DEFAULT };
  for (const r of d.alert_rules?.sensors ?? [])
    sensorRules[r.role] = {
      on: true,
      warning: String(r.warning ?? SENSOR_DEFAULT.warning),
      alert: String(r.alert ?? SENSOR_DEFAULT.alert),
    };
  const di = d.alert_rules?.di;
  return {
    ...names,
    use,
    training: (d.training_periods?.length ? d.training_periods : [undefined]).map(period),
    validation: period(d.validation_period),
    filters: (d.mode_filters ?? []).join("\n"),
    di: { warning: String(di?.warning ?? 15), alert: String(di?.alert ?? 25) },
    sensorRules,
  };
}

const WHOLE = /^\d+$/;
const NUMBER = /^\d+(\.\d+)?$/;
const NAME = /^[A-Za-z0-9 _.-]{1,64}$/;
const MODEL_NAME = /^[A-Za-z0-9_.-]{1,64}$/;

function periodProblem(p: Period, label: string): string | null {
  if (!WHOLE.test(p.start) || !WHOLE.test(p.end)) return `${label}: enter whole numbers of days.`;
  if (toNumber(p.start) <= toNumber(p.end))
    return `${label}: the start is further back than the end.`;
  return null;
}

function limitsProblem(l: Limits, label: string): string | null {
  if (!NUMBER.test(l.warning) || !NUMBER.test(l.alert)) return `${label}: enter numbers.`;
  if (!(0 < toNumber(l.warning) && toNumber(l.warning) < toNumber(l.alert)))
    return `${label}: the warning limit is above 0 and below the alert limit.`;
  return null;
}

/** What is wrong with the form, in words; empty when it can be saved. */
export function formProblems(f: TemplateForm, roles: readonly string[]): string[] {
  const out: string[] = [];
  if (!NAME.test(f.name.trim()))
    out.push("Name: 1 to 64 letters, digits, spaces, '.', '_' or '-'.");
  if (!MODEL_NAME.test(f.model_name.trim()))
    out.push("Model name: 1 to 64 letters, digits, '.', '_' or '-' (no spaces).");
  const used = roles.filter((r) => f.use[r] !== "off");
  if (used.length < 3)
    out.push("Use at least 3 roles: the model estimates each sensor from the others.");
  f.training.forEach((p, i) => {
    const problem = periodProblem(p, `Training period ${i + 1}`);
    if (problem) out.push(problem);
  });
  const v = periodProblem(f.validation, "Validation period");
  if (v) out.push(v);
  const di = limitsProblem(f.di, "Deviation Index limits");
  if (di) out.push(di);
  for (const r of used) {
    const rule = f.sensorRules[r];
    if (rule?.on) {
      const problem = limitsProblem(rule, `Alert rule on ${r}`);
      if (problem) out.push(problem);
    }
  }
  for (const line of f.filters
    .split("\n")
    .map((l) => l.trim())
    .filter(Boolean)) {
    for (const [, role] of line.matchAll(/\{([a-z0-9_]+)\}/g))
      if (!roles.includes(role!)) out.push(`Mode filter "${line}": the type has no role ${role}.`);
  }
  return out;
}

/** The definition to save: the form's fields over the original's other keys (algorithm,
 * parameters), which the form does not change. Without an algorithm, a model gets the
 * default for its equipment type. */
export function definitionFrom(
  f: TemplateForm,
  roles: readonly string[],
  original: Record<string, unknown> | null,
): Record<string, unknown> {
  const rel = (p: Period) => ({ start: `-${p.start}d`, end: `-${p.end}d` });
  const used = roles.filter((r) => f.use[r] !== "off");
  return {
    ...(original ?? {}),
    sensors: used.map((role) => ({ role, required: f.use[role] === "required" })),
    training_periods: f.training.map(rel),
    validation_period: rel(f.validation),
    mode_filters: f.filters
      .split("\n")
      .map((l) => l.trim())
      .filter(Boolean),
    alert_rules: {
      di: { warning: toNumber(f.di.warning), alert: toNumber(f.di.alert) },
      sensors: used
        .filter((r) => f.sensorRules[r]?.on)
        .map((role) => ({
          role,
          warning: toNumber(f.sensorRules[role]!.warning),
          alert: toNumber(f.sensorRules[role]!.alert),
        })),
    },
  };
}
