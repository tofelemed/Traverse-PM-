/** A failure mode or a model template in words, line by line, to compare two versions of it. */
import type { ModeBody, TemplateBody } from "../../api/standardContent";
import { DIRECTION, NEED } from "../diagnostics/diagnosticsModel";
import { algorithmName } from "../models/algorithmName";
import { parameters } from "../models/parameters";

export interface Line {
  section: string;
  what: string;
  value: string;
}
type RoleName = (code: string) => string;

export interface Compared {
  section: string;
  what: string;
  ours: string | null;
  standard: string | null;
}

export function modeLines(m: ModeBody, role: RoleName): Line[] {
  const line = (section: string) => (what: string, value: string) => ({ section, what, value });
  return [
    ...[
      line("Failure mode")("Name", m.name),
      line("Failure mode")("ISO 14224", m.iso_code ?? "None"),
      line("Failure mode")("Description", m.description || "None"),
    ],
    ...m.symptoms.map((s) =>
      line("Symptoms")(
        role(s.role),
        [
          DIRECTION[s.direction],
          `weight ${s.weight}`,
          ...(s.need && s.need !== "usual"
            ? [`${NEED[s.need].toLowerCase()} if not measured`]
            : []),
        ].join(", "),
      ),
    ),
    ...m.tasks.map((t) =>
      line("Recommended tasks")(
        t.description,
        [t.by, t.needs, t.hours && `${t.hours} h`, t.parts && `Parts: ${t.parts}`]
          .filter(Boolean)
          .join(", ") || "No details",
      ),
    ),
  ];
}

const days = (p: { start: string; end: string }) =>
  `${[p.start, p.end].map((d) => d.replace(/^-(\d+)d$/, "$1")).join(" to ")} days before`;

export function templateLines(t: TemplateBody, role: RoleName): Line[] {
  const d = t.definition;
  const line = (section: string) => (what: string, value: string) => ({ section, what, value });
  const limits = (l: { warning?: number; alert?: number }) =>
    `Warning ${l.warning}, alert ${l.alert}`;
  return [
    ...[
      line("Template")("Name of each model", t.model_name),
      line("Template")("Description", t.description || "None"),
      line("Template")("Algorithm", d.algorithm ? algorithmName(d.algorithm) : "Default"),
      line("Template")(
        "Operating mode",
        (d.mode_filters ?? [])
          .map((f) => f.replace(/\{(\w+)\}/g, (_, r: string) => role(r)))
          .join("; ") || "Always",
      ),
    ],
    ...parameters(d.params ?? {}, role).map(([k, v]) => line("Template")(k, v)),
    line("Template")("Training", (d.training_periods ?? []).map(days).join("; ") || "None"),
    ...(d.validation_period ? [line("Template")("Validation", days(d.validation_period))] : []),
    ...(d.sensors ?? []).map((s) =>
      line("Roles")(role(s.role), s.required ? "Required" : "Optional"),
    ),
    ...(d.alert_rules?.di
      ? [line("Alert limits")("Deviation Index, %", limits(d.alert_rules.di))]
      : []),
    ...(d.alert_rules?.sensors ?? []).map((r) => line("Alert limits")(role(r.role), limits(r))),
  ];
}

/** Both versions beside each other, in the order of the standard; what only the plant has
 * follows in its section. */
export function compare(ours: Line[], standard: Line[]): Compared[] {
  const same = (a: Line, b: Line) => a.section === b.section && a.what === b.what;
  const sections = [...new Set([...standard, ...ours].map((l) => l.section))];
  return sections.flatMap((section) => [
    ...standard
      .filter((l) => l.section === section)
      .map((l) => ({
        section,
        what: l.what,
        ours: ours.find((o) => same(o, l))?.value ?? null,
        standard: l.value,
      })),
    ...ours
      .filter((o) => o.section === section && !standard.some((l) => same(o, l)))
      .map((o) => ({ section, what: o.what, ours: o.value, standard: null })),
  ]);
}
