import type { Comparison } from "../api/assets";
import type {
  CalculatedChoices,
  CalculatedPreview,
  CalculatedValue,
  ChoiceTag,
  Formula,
  FormulaConstant,
} from "../api/calculated";

/** Calculated values and comparisons in the API's shape, for the unit and the browser tests. */

const TYPES = ["centrifugal_pump", "pump"];
const PRESSURES = ["barg", "bara", "kPag", "MPag", "psig"];
const LIQUID_FLOWS = ["m³/h", "kg/h", "t/h"];

const number = (key: string, name: string, c: Partial<FormulaConstant>): FormulaConstant => ({
  key,
  kind: "number",
  name,
  help: "",
  unit: "",
  low: null,
  high: null,
  default: null,
  required: true,
  when: {},
  unless: null,
  with_input: null,
  options: {},
  x: "",
  y: "",
  ...c,
});

const DENSITY = number("density", "Density", {
  unit: "kg/m³",
  low: 1,
  high: 3000,
  unless: "density",
});
const pressures = [
  {
    key: "suction_pressure",
    name: "Suction pressure",
    required: true,
    units: PRESSURES,
    roles: ["suction_pressure"],
  },
  {
    key: "discharge_pressure",
    name: "Discharge pressure",
    required: true,
    units: PRESSURES,
    roles: ["discharge_pressure"],
  },
];
const flow = {
  key: "flow",
  name: "Flow",
  required: true,
  units: LIQUID_FLOWS,
  roles: ["flow"],
};
const density = {
  key: "density",
  name: "Density",
  required: false,
  units: ["kg/m³"],
  roles: [],
};
const MASS = { flow: ["kg/h", "t/h"] };

export const FORMULAS: Formula[] = [
  {
    code: "pump_head",
    name: "Differential head",
    group: "Pump",
    types: TYPES,
    unit: "m",
    role: "differential_head",
    help: "Discharge less suction pressure as a height of liquid.",
    inputs: [
      ...pressures,
      {
        key: "running",
        name: "Running signal",
        required: true,
        units: ["A", "kW", "rpm", ...LIQUID_FLOWS],
        roles: ["motor_power", "motor_current", "speed", "flow"],
      },
      density,
    ],
    constants: [DENSITY],
    runs_on: "running",
  },
  {
    code: "pump_efficiency",
    name: "Pump efficiency",
    group: "Pump",
    types: TYPES,
    unit: "%",
    role: "pump_efficiency",
    help: "Hydraulic power over shaft power.",
    inputs: [
      flow,
      ...pressures,
      {
        key: "power",
        name: "Shaft or motor power",
        required: true,
        units: ["kW", "MW", "hp"],
        roles: ["motor_power"],
      },
      density,
    ],
    constants: [
      number("motor_efficiency", "Motor efficiency", {
        help: "100 when the shaft power is measured.",
        unit: "%",
        low: 50,
        high: 100,
      }),
      { ...DENSITY, when: MASS },
    ],
    runs_on: "flow",
  },
  {
    code: "pump_head_deviation",
    name: "Head against the design curve",
    group: "Pump",
    types: TYPES,
    unit: "%",
    role: null,
    help: "In per cent of the head the curve gives at the same flow.",
    inputs: [
      {
        key: "head",
        name: "Differential head",
        required: true,
        units: ["m"],
        roles: ["differential_head"],
      },
      flow,
      {
        key: "speed",
        name: "Speed, if it varies",
        required: false,
        units: ["rpm"],
        roles: ["speed"],
      },
      density,
    ],
    constants: [
      number("curve", "Design curve", { kind: "curve", x: "Flow (m³/h)", y: "Head (m)" }),
      number("design_speed", "Speed of the curve", {
        unit: "rpm",
        low: 1,
        high: 100_000,
        with_input: "speed",
      }),
      { ...DENSITY, when: MASS },
    ],
    runs_on: "flow",
  },
];

const tag = (
  id: number,
  asset: string,
  name: string,
  role: string | null,
  unit: string,
): ChoiceTag => ({
  id,
  source_name: `${asset}.${name}`,
  description: "",
  asset_code: asset,
  unit,
  role,
  range_lo: 0,
  range_hi: 100,
});

/** A pump with everything its efficiency needs. */
export const pumpTags = (asset: string): ChoiceTag[] => [
  tag(41, asset, "FI", "flow", "m³/h"),
  tag(42, asset, "PI1", "suction_pressure", "barg"),
  tag(43, asset, "PI2", "discharge_pressure", "barg"),
  tag(44, asset, "JI", "motor_power", "kW"),
  tag(45, asset, "TI", "de_bearing_temp", "°C"),
];

export const choicesOf = (asset: string, tags = pumpTags(asset)): CalculatedChoices => ({
  formulas: FORMULAS,
  tags,
});

export function efficiencyOf(
  asset: { id: number; code: string },
  more: Partial<CalculatedValue> = {},
): CalculatedValue {
  const input = ({ id, source_name, asset_code }: ChoiceTag) => ({
    tag_id: id,
    source_name,
    asset_code,
  });
  const [f, suction, discharge, power] = pumpTags(asset.code);
  return {
    revision: 1,
    tag: {
      id: 90,
      asset_id: asset.id,
      asset_code: asset.code,
      source: "PMP-calculated",
      source_name: `${asset.code}.PUMP_EFFICIENCY`,
      description: "Pump efficiency",
      unit: "%",
      interval_s: 60,
      range_lo: 0,
      range_hi: 100,
      alarm_lo: null,
      alarm_hi: null,
      trip_lo: null,
      trip_hi: null,
      takes_zones: false,
      zone_ab: null,
      zone_bc: null,
      zone_cd: null,
      role: "pump_efficiency",
      has_history: true,
      calculated: true,
    },
    formula: "pump_efficiency",
    formula_name: "Pump efficiency",
    inputs: {
      flow: input(f!),
      suction_pressure: input(suction!),
      discharge_pressure: input(discharge!),
      power: input(power!),
    },
    constants: { motor_efficiency: 94, running_above: 10 },
    history_from: "2026-07-01T00:00:00Z",
    computed_until: "2026-10-21T08:15:00Z",
    past: null,
    models: [],
    ...more,
  };
}

const HOUR = 3_600_000;

/** The last seven days of a pump that stood still for a day. */
export function previewOf(now: number): CalculatedPreview {
  const hours = Array.from({ length: 168 }, (_, i) => i).filter((i) => i < 72 || i >= 96);
  return {
    start: new Date(now - 168 * HOUR).toISOString(),
    end: new Date(now).toISOString(),
    unit: "%",
    ts: hours.map((i) => new Date(now - (168 - i) * HOUR).toISOString()),
    mean: hours.map((i) => 72 + Math.sin(i / 9)),
    values: 8640,
    bad: 0,
    without_input: 0,
    stopped: 1440,
    impossible: 0,
    range_lo: 0,
    range_hi: 100,
  };
}

/** Machines side by side over a day; the second one stood still for three hours. */
export function comparisonOf(
  machines: readonly { id: number; code: string; name: string }[],
  now: number,
  role: string | null = null,
): Comparison {
  const measurements = [
    { role: "de_bearing_temp", name: "Drive-end bearing temperature", unit: "°C" },
    { role: "flow", name: "Flow", unit: "m³/h" },
  ];
  const chosen = measurements.find((m) => m.role === role) ?? measurements[0]!;
  const steps = Array.from({ length: 24 }, (_, i) => i);
  return {
    step_s: 3600,
    ts: steps.map((i) => new Date(now - (24 - i) * HOUR).toISOString()),
    role: chosen.role,
    unit: chosen.unit,
    measurements,
    machines: machines.map((m, k) => ({
      asset_id: m.id,
      code: m.code,
      name: m.name,
      tag: `${m.code}.${chosen.role === "flow" ? "FI" : "TI"}`,
      health: steps.map((i) => (k === 1 && i >= 8 && i < 11 ? null : 90 - 5 * k)),
      values: steps.map((i) => (k === 1 && i >= 8 && i < 11 ? null : 60 + 4 * k + Math.sin(i))),
    })),
  };
}
