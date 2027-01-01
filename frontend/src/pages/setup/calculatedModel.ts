/** What the form of a calculated value asks for, and what it sends. */
import type {
  CalculatedValue,
  ChoiceTag,
  ConstantValue,
  Formula,
  FormulaConstant,
  FormulaInput,
} from "../../api/calculated";
import { numberField, readNumber } from "../../app/numbers";

export const RUNNING_ABOVE = "running_above";
const FIRST_POINTS = 3;

export type Points = [string, string][];
export interface Typed {
  /** Input and tag; 0: none. */
  inputs: Record<string, number>;
  /** Numbers as typed, and the code of a choice. */
  texts: Record<string, string>;
  curves: Record<string, Points>;
}

export const fits = (input: FormulaInput, tag: ChoiceTag): boolean =>
  input.units.includes(tag.unit);

/** The tag of this equipment with the first role an input is known by, in a unit it takes. */
function byRole(input: FormulaInput, tags: readonly ChoiceTag[], asset: string): number {
  for (const role of input.roles) {
    const tag = tags.find((t) => t.asset_code === asset && t.role === role && fits(input, t));
    if (tag) return tag.id;
  }
  return 0;
}

/** A tag that has the role of an input, in a unit the formula cannot use. */
export const wrongUnit = (
  input: FormulaInput,
  tags: readonly ChoiceTag[],
  asset: string,
): ChoiceTag | undefined =>
  tags.find((t) => t.asset_code === asset && input.roles.includes(t.role ?? "") && !fits(input, t));

const emptyPoints = (): Points => Array.from({ length: FIRST_POINTS }, () => ["", ""]);

/** A new form: inputs by role, constants at their usual value. */
export function blank(formula: Formula, tags: readonly ChoiceTag[], asset: string): Typed {
  return {
    inputs: Object.fromEntries(formula.inputs.map((i) => [i.key, byRole(i, tags, asset)])),
    texts: Object.fromEntries(
      formula.constants
        .filter((c) => c.kind !== "curve")
        .map((c) => [c.key, c.default === null ? "" : String(c.default)]),
    ),
    curves: Object.fromEntries(
      formula.constants.filter((c) => c.kind === "curve").map((c) => [c.key, emptyPoints()]),
    ),
  };
}

/** The form as it was saved. */
export function saved(formula: Formula, value: CalculatedValue): Typed {
  const typed = blank(formula, [], "");
  for (const i of formula.inputs) typed.inputs[i.key] = value.inputs[i.key]?.tag_id ?? 0;
  for (const [key, constant] of Object.entries(value.constants)) {
    if (Array.isArray(constant))
      typed.curves[key] = constant.map(([x, y]) => [String(x), String(y)]);
    else typed.texts[key] = String(constant);
  }
  return typed;
}

/** Whether a constant is asked for, with the tags that are chosen. */
export function asked(
  c: FormulaConstant,
  inputs: Record<string, number>,
  tags: readonly ChoiceTag[],
): boolean {
  if (c.unless && inputs[c.unless]) return false;
  if (c.with_input && !inputs[c.with_input]) return false;
  const when = Object.entries(c.when);
  return (
    !when.length ||
    when.some(([key, units]) => units.includes(tags.find((t) => t.id === inputs[key])?.unit ?? ""))
  );
}

/** What is sent, with everything that is missing or unclear listed in `problems`. */
export function read(
  formula: Formula,
  typed: Typed,
  tags: readonly ChoiceTag[],
  problems: string[],
): { inputs: Record<string, number>; constants: Record<string, ConstantValue> } {
  const inputs: Record<string, number> = {};
  for (const i of formula.inputs) {
    const id = typed.inputs[i.key];
    if (id) inputs[i.key] = id;
    else if (i.required) problems.push(`Choose the tag for ${i.name.toLowerCase()}.`);
  }
  const constants: Record<string, ConstantValue> = {};
  for (const c of formula.constants.filter((x) => asked(x, inputs, tags))) {
    const text = typed.texts[c.key] ?? "";
    if (c.kind === "choice") constants[c.key] = text;
    else if (c.kind === "curve") {
      const filled = (typed.curves[c.key] ?? []).filter(([x, y]) => x.trim() || y.trim());
      const points = filled.map(([x, y]) => [readNumber(x), readNumber(y)]);
      if (points.length < 2) problems.push(`Give at least two points of the ${lower(c.name)}.`);
      else if (points.some(([x, y]) => x === null || y === null))
        problems.push(`A point of the ${lower(c.name)} is not clear as two numbers.`);
      else constants[c.key] = points as [number, number][];
    } else {
      const n = numberField(text, lower(c.name), problems, !c.required);
      if (n !== null) constants[c.key] = n;
    }
  }
  const limit = numberField(
    typed.texts[RUNNING_ABOVE] ?? "",
    "limit above which it runs",
    problems,
  );
  if (limit !== null) constants[RUNNING_ABOVE] = limit;
  return { inputs, constants };
}

/** "Heat capacity" within a sentence; a name that begins with a symbol stays as it is. */
export const lower = (name: string): string =>
  /^[A-Z][a-z]/.test(name) ? name[0]!.toLowerCase() + name.slice(1) : name;

/** "Calculating the past, 40 %", or null when all of it is there. */
export function pastText(past: CalculatedValue["past"]): string | null {
  if (!past) return null;
  if (past.status === "failed") return "Calculating the past failed";
  if (past.status !== "running" || past.percent === null) return "Calculating the past";
  return `Calculating the past, ${Math.round(past.percent)} %`;
}
