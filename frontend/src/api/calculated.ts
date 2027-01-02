import { api } from "./client";
import type { Tag } from "./types";

/** Calculated values: tags PMP calculates from other tags with a formula of its library. */

export interface FormulaInput {
  key: string;
  name: string;
  required: boolean;
  /** The units a tag for it may have. */
  units: string[];
  /** The roles it is found by, the first one first. */
  roles: string[];
}

export interface FormulaConstant {
  key: string;
  kind: "number" | "choice" | "curve";
  name: string;
  help: string;
  unit: string;
  low: number | null;
  high: number | null;
  default: number | string | null;
  required: boolean;
  /** Needed only if one of these inputs has a tag in one of these units. */
  when: Record<string, string[]>;
  /** Not needed when this input is given. */
  unless: string | null;
  /** Needed only when this input is given. */
  with_input: string | null;
  options: Record<string, string>;
  /** What the points of a curve run over, and what they give. */
  x: string;
  y: string;
}

export interface Formula {
  code: string;
  name: string;
  group: string;
  types: string[];
  unit: string;
  /** The role of the result. */
  role: string | null;
  help: string;
  inputs: FormulaInput[];
  constants: FormulaConstant[];
  /** The machine runs while this input is above the constant `running_above`. */
  runs_on: string;
}

export interface ChoiceTag {
  id: number;
  source_name: string;
  description: string;
  asset_code: string;
  unit: string;
  role: string | null;
  range_lo: number;
  range_hi: number;
}

export interface CalculatedChoices {
  formulas: Formula[];
  tags: ChoiceTag[];
}

export type ConstantValue = number | string | [number, number][];

export interface CalculatedSetup {
  asset: string;
  formula: string;
  inputs: Record<string, number>;
  constants: Record<string, ConstantValue>;
}

export interface CalculatedNew extends CalculatedSetup {
  name: string;
  description: string;
  range_lo: number;
  range_hi: number;
}

export interface CalculatedValue {
  tag: Tag;
  /** Counts the changes of inputs and constants. */
  revision: number;
  formula: string;
  formula_name: string;
  /** All null: a tag on equipment the user may not see. */
  inputs: Record<
    string,
    { tag_id: number | null; source_name: string | null; asset_code: string | null }
  >;
  constants: Record<string, ConstantValue>;
  history_from: string | null;
  computed_until: string;
  /** Null: all of the past is calculated. */
  past: { status: string; percent: number | null; error: string | null } | null;
  /** Models in service that use it: a change asks for their retraining. */
  models: string[];
}

export interface CalculatedPreview {
  start: string;
  end: string;
  unit: string;
  ts: string[];
  mean: number[];
  values: number;
  bad: number;
  without_input: number;
  stopped: number;
  impossible: number;
  range_lo: number;
  range_hi: number;
}

export function fetchCalculatedChoices(
  asset: string,
  signal?: AbortSignal,
): Promise<CalculatedChoices> {
  return api<CalculatedChoices>("/calculated-values/choices", { query: { asset }, signal });
}

export function fetchCalculated(asset: string, signal?: AbortSignal): Promise<CalculatedValue[]> {
  return api<CalculatedValue[]>("/calculated-values", { query: { asset }, signal });
}

export function previewCalculated(setup: CalculatedSetup): Promise<CalculatedPreview> {
  return api<CalculatedPreview>("/calculated-values/preview", { method: "POST", body: setup });
}

export function addCalculated(value: CalculatedNew): Promise<CalculatedValue> {
  return api<CalculatedValue>("/calculated-values", { method: "POST", body: value });
}

export function changeCalculated(
  tagId: number,
  change: Pick<CalculatedSetup, "inputs" | "constants"> & { seen?: number },
): Promise<CalculatedValue> {
  return api<CalculatedValue>(`/calculated-values/${tagId}`, { method: "PUT", body: change });
}

export function removeCalculated(tagId: number): Promise<void> {
  return api<void>(`/calculated-values/${tagId}`, { method: "DELETE" });
}
