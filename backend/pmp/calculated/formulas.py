"""The library of formulas a calculated value is made with.

A formula gives NaN where the figures cannot be right, so no value is stored there; what
counts as that is written beside each.

The structure of the valve formulas is that of IEC 60534-2-1, without the corrections for
fittings, viscosity and low Reynolds numbers.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

import numpy as np
import numpy.typing as npt

from pmp.calculated.domain import (
    Array,
    CalculationError,
    Choice,
    Constant,
    Curve,
    Formula,
    Frame,
    Input,
    Point,
)
from pmp.registry import NORMAL_MOLAR_VOLUME, STANDARD_MOLAR_VOLUME

GRAVITY = 9.80665  # m/s²
GAS_CONSTANT = 8.314462618  # kJ/(kmol·K)
WATER_DENSITY = 999.0  # kg/m³ at 15 °C, the reference of a relative density (IEC 60534-2-1)

# Volume of a kmol of gas at the reference conditions of the unit its flow is given in, m³.
MOLAR_VOLUME = {
    "Nm³/h": NORMAL_MOLAR_VOLUME,
    "kNm³/h": NORMAL_MOLAR_VOLUME,
    "Sm³/h": STANDARD_MOLAR_VOLUME,
    "MMSCFD": STANDARD_MOLAR_VOLUME,
}

# Differences below these are within the error of plant instruments, so what is divided by
# them says nothing.
MIN_RATIO = 1.1  # discharge over suction pressure of a compressor
MIN_RISE = 2.0  # K, of a compressor
MIN_APPROACH = 0.5  # K, between the two streams at either end of an exchanger
MIN_DROP = 0.1  # bar, over a valve

# The unit each quantity is converted to.
PRESSURE = {"pressure_gauge": "barg", "pressure_absolute": "bara"}
TEMPERATURE = {"temperature": "K"}
LIQUID_FLOW = {"volume_flow": "m³/h", "mass_flow": "kg/h"}
GAS_FLOW = {"mass_flow": "kg/h", "standard_volume_flow": "Nm³/h"}
ANY_FLOW = LIQUID_FLOW | GAS_FLOW
RUNNING = {
    "current": "A",
    "power": "kW",
    "rotational_speed": "rpm",
    **ANY_FLOW,
}


GROUPS = {
    "pump": "Pump",
    "compressor": "Compressor",
    "heat": "Heat exchanger or boiler",
    "valve": "Control valve",
}

_PUMPS = ("centrifugal_pump", "plunger_pump")
_COMPRESSORS = ("centrifugal_compressor", "reciprocating_compressor")
_BOILERS = ("waste_heat_boiler",)
_VALVES = ("control_valve",)

_SUCTION = Input("suction_pressure", "Suction pressure", PRESSURE, ("suction_pressure",))
_DISCHARGE = Input("discharge_pressure", "Discharge pressure", PRESSURE, ("discharge_pressure",))
_LIQUID = Input("flow", "Flow", LIQUID_FLOW, ("flow",))
_RUNS = Input(
    "running",
    "Running signal",
    RUNNING,
    ("motor_power", "motor_current", "speed", "flow", "suction_flow", "suction_mass_flow"),
)
_DENSITY_INPUT = Input("density", "Density", {"density": "kg/m³"}, required=False)
_ATMOSPHERE = Constant(
    "atmospheric_pressure",
    "Atmospheric pressure",
    "bara",
    0.5,
    1.1,
    1.013,
    help="At the height of the site; it makes gauge pressures absolute.",
)
_DENSITY = Constant("density", "Density", "kg/m³", 1.0, 3000.0, unless="density")
_IF_MASS_FLOW = replace(_DENSITY, when={"flow": ("mass_flow",)})


def _atmosphere(*inputs: str) -> Constant:
    return replace(_ATMOSPHERE, when=dict.fromkeys(inputs, ("pressure_gauge",)))


# ---------------------------------------------------------------- shared arithmetic


def _volume(f: Frame) -> Array:
    """The flow in m³/h."""
    flow = f.inputs["flow"]
    return flow / _rho(f) if f.measures("flow", "mass_flow") else flow


def _rho(f: Frame) -> Array | float:
    return f.inputs["density"] if "density" in f.inputs else f.number("density")


def _absolute(f: Frame, key: str) -> Array:
    """A pressure in bar absolute; NaN below a vacuum, which no instrument can mean."""
    value = f.inputs[key]
    if f.measures(key, "pressure_gauge"):
        value = value + f.number("atmospheric_pressure")
    return np.where(value > 0, value, np.nan)


def _where(holds: npt.NDArray[np.bool_], value: Array) -> Array:
    return np.where(holds, value, np.nan)


def _on_curve(points: Sequence[Point], x: Array) -> Array:
    """The line through the points at x; NaN beyond them, as nothing is known there."""
    xs, ys = (np.array(c, dtype=np.float64) for c in zip(*points, strict=True))
    return np.interp(x, xs, ys, left=np.nan, right=np.nan)


# ---------------------------------------------------------------- pumps


def _pressure_rise(f: Frame) -> Array:
    """In bar. Both gauge or both absolute (checked), so the atmosphere cancels out."""
    return f.inputs["discharge_pressure"] - f.inputs["suction_pressure"]


def _pump_head(f: Frame) -> Array:
    return _pressure_rise(f) * 1e5 / (_rho(f) * GRAVITY)


def _pump_power(f: Frame) -> Array:
    return _volume(f) / 3600 * _pressure_rise(f) * 100


def _pump_efficiency(f: Frame) -> Array:
    shaft = f.inputs["power"] * f.number("motor_efficiency") / 100
    return 100 * _pump_power(f) / _where(shaft > 0, shaft)


def _speed_ratio(f: Frame) -> Array | float:
    if "speed" not in f.inputs:
        return 1.0
    ratio = f.inputs["speed"] / f.number("design_speed")
    return np.where(ratio > 0, ratio, np.nan)


def _head_deviation(f: Frame) -> Array:
    """Affinity laws: flow goes with the speed, head with its square."""
    ratio = _speed_ratio(f)
    expected = _on_curve(f.points("curve"), _volume(f) / ratio) * ratio**2
    return 100 * (f.inputs["head"] / _where(expected > 0, expected) - 1)


def _efficiency_deviation(f: Frame) -> Array:
    return f.inputs["efficiency"] - _on_curve(f.points("curve"), _volume(f) / _speed_ratio(f))


_SPEED = Input(
    "speed", "Speed, if it varies", {"rotational_speed": "rpm"}, ("speed",), required=False
)
_DESIGN_SPEED = Constant(
    "design_speed", "Speed of the curve", "rpm", 1.0, 100_000.0, with_input="speed"
)

# ---------------------------------------------------------------- compressors


def _slope(f: Frame) -> Array:
    """(n - 1)/n of the polytropic path through the two measured states of the gas."""
    ratio = _absolute(f, "discharge_pressure") / _absolute(f, "suction_pressure")
    hot, cold = f.inputs["discharge_temp"], f.inputs["suction_temp"]
    holds = (ratio >= MIN_RATIO) & (hot - cold >= MIN_RISE) & (cold > 0)
    slope = np.log(np.where(holds, hot / cold, np.nan)) / np.log(np.where(holds, ratio, np.nan))
    return _where(slope < 1, slope)


def _exponent(f: Frame) -> Array:
    return 1 / (1 - _slope(f))


def _polytropic_head(f: Frame) -> Array:
    slope = _slope(f)
    ratio = _absolute(f, "discharge_pressure") / _absolute(f, "suction_pressure")
    gas = f.number("compressibility") * GAS_CONSTANT / f.number("molar_mass")
    return gas * f.inputs["suction_temp"] * (ratio**slope - 1) / slope


def _polytropic_efficiency(f: Frame) -> Array:
    k = f.number("heat_capacity_ratio")
    return 100 * (k - 1) / k / _slope(f)


_GAS_STATE = (
    _SUCTION,
    _DISCHARGE,
    Input("suction_temp", "Suction temperature", TEMPERATURE, ("suction_temp",)),
    Input("discharge_temp", "Discharge temperature", TEMPERATURE, ("discharge_temp",)),
    _RUNS,
)
_BOTH = _atmosphere("suction_pressure", "discharge_pressure")
_HEAT_RATIO = Constant(
    "heat_capacity_ratio",
    "Heat capacity ratio k",
    "",
    1.01,
    1.7,
    help="cp/cv of the gas, the mean of suction and discharge.",
)
_MOLAR_MASS = Constant("molar_mass", "Molar mass", "kg/kmol", 2.0, 200.0)
_COMPRESSIBILITY = Constant("compressibility", "Compressibility Z", "", 0.2, 2.0, 1.0)

# ---------------------------------------------------------------- heat


def _mass(f: Frame) -> Array:
    """The flow in kg/h. The density of a gas flow at reference conditions is the one at those
    of its own unit, and the flow was converted to Nm³/h."""
    flow = f.inputs["flow"]
    if f.measures("flow", "standard_volume_flow"):
        flow = flow * MOLAR_VOLUME[f.units["flow"]] / NORMAL_MOLAR_VOLUME
    return flow if f.measures("flow", "mass_flow") else flow * _rho(f)


def _heat_duty(f: Frame) -> Array:
    """kW. Of a stream that cools or warms: the heat it gives up or takes up."""
    change = np.abs(f.inputs["inlet_temp"] - f.inputs["outlet_temp"])
    return _mass(f) / 3600 * f.number("heat_capacity") * change


def _log_mean(one: Array, other: Array) -> Array:
    """The log mean of the differences at the two ends; their mean where they are equal."""
    holds = (one >= MIN_APPROACH) & (other >= MIN_APPROACH)
    one, other = np.where(holds, one, np.nan), np.where(holds, other, np.nan)
    equal = np.abs(one - other) < 1e-6 * (one + other)
    return np.where(
        equal, (one + other) / 2, (one - other) / np.log(np.where(equal, 2, one / other))
    )


def _exchanger_ua(f: Frame) -> Array:
    hot_in, hot_out, cold_in, cold_out = (
        f.inputs[k] for k in ("hot_inlet", "hot_outlet", "cold_inlet", "cold_outlet")
    )
    change = hot_in - hot_out if f.constants["stream"] == "hot" else cold_out - cold_in
    duty = _mass(f) / 3600 * f.number("heat_capacity") * _where(change > 0, change)
    if f.constants["arrangement"] == "counter":
        mean = _log_mean(hot_in - cold_out, hot_out - cold_in)
    else:
        mean = _log_mean(hot_in - cold_in, hot_out - cold_out)
    return duty / (f.number("correction") * mean)


def saturation_temperature(pressure: Array) -> Array:
    """Of steam in K at a pressure in bar absolute (IAPWS-IF97, equation 31)."""
    beta = (pressure / 10) ** 0.25
    e = beta**2 - 17.073846940092 * beta + 14.915108613530
    f = 1167.0521452767 * beta**2 + 12020.824702470 * beta - 4823.2657361591
    g = -724213.16703206 * beta**2 - 3232555.0322333 * beta + 405113.40542057
    d = 2 * g / (-f - np.sqrt(f**2 - 4 * e * g))
    n9, n10 = -0.23855557567849, 650.17534844798
    return (n10 + d - np.sqrt((n10 + d) ** 2 - 4 * (n9 + n10 * d))) / 2


def _boiler_ua(f: Frame) -> Array:
    """The water boils at one temperature, the saturation temperature at drum pressure."""
    pressure = _absolute(f, "steam_pressure")
    boiling = saturation_temperature(np.where(pressure < 220, pressure, np.nan))
    duty = f.inputs["flow"] / 3600 * f.number("heat_per_kg")
    mean = _log_mean(f.inputs["gas_inlet"] - boiling, f.inputs["gas_outlet"] - boiling)
    return duty / mean


_HEAT_CAPACITY = Constant("heat_capacity", "Heat capacity", "kJ/(kg·K)", 0.1, 15.0)
_STREAM_DENSITY = replace(
    _DENSITY,
    when={"flow": ("volume_flow", "standard_volume_flow")},
    help="For a flow in Nm³/h or Sm³/h, the density at those conditions.",
)

# ---------------------------------------------------------------- control valves


def _drop(f: Frame, before: Array) -> Array:
    """The pressure drop in bar; NaN when it is too small to divide by."""
    drop = before - _absolute(f, "outlet_pressure")
    return _where(drop >= MIN_DROP, drop)


def _liquid_coefficient(f: Frame) -> Array:
    """Above the choked drop the liquid flashes and more drop gives no more flow."""
    before = _absolute(f, "inlet_pressure")
    drop = _drop(f, before)
    if "recovery_factor" in f.constants:
        vapour = f.number("vapour_pressure")
        critical_ratio = 0.96 - 0.28 * np.sqrt(vapour / f.number("critical_pressure"))
        choked = f.number("recovery_factor") ** 2 * (before - critical_ratio * vapour)
        drop = np.minimum(drop, _where(choked > 0, choked))
    return _volume(f) * np.sqrt(_rho(f) / WATER_DENSITY / drop)


def _gas_coefficient(f: Frame) -> Array:
    """From the mass flow; above the critical pressure ratio more drop gives no more flow."""
    before = _absolute(f, "inlet_pressure")
    flow = f.inputs["flow"]
    if f.measures("flow", "standard_volume_flow"):
        flow = flow / NORMAL_MOLAR_VOLUME * f.number("molar_mass")
    gas = f.number("compressibility") * GAS_CONSTANT / f.number("molar_mass")  # kJ/(kg·K)
    density = before * 100 / (gas * f.inputs["inlet_temp"])
    critical = f.number("heat_capacity_ratio") / 1.4 * f.number("critical_ratio")
    x = np.minimum(_drop(f, before) / before, critical)
    expansion = 1 - x / (3 * critical)
    return flow / (31.6 * expansion * np.sqrt(x * before * density))


def _coefficient_deviation(f: Frame) -> Array:
    expected = _on_curve(f.points("curve"), f.inputs["opening"])
    return 100 * (f.inputs["coefficient"] / _where(expected > 0, expected) - 1)


_BEFORE = Input("inlet_pressure", "Pressure before the valve", PRESSURE)
_AFTER = Input("outlet_pressure", "Pressure after the valve", PRESSURE, ("downstream_pressure",))
_VALVE_ATMOSPHERE = _atmosphere("inlet_pressure", "outlet_pressure")

# ---------------------------------------------------------------- the library

FORMULAS: tuple[Formula, ...] = (
    Formula(
        code="pump_head",
        name="Differential head",
        group="pump",
        types=_PUMPS,
        unit="m",
        inputs=(_SUCTION, _DISCHARGE, _RUNS, _DENSITY_INPUT),
        constants=(_DENSITY,),
        runs_on="running",
        compute=_pump_head,
        role="differential_head",
        help="Discharge less suction pressure as a height of liquid.",
    ),
    Formula(
        code="pump_hydraulic_power",
        name="Hydraulic power",
        group="pump",
        types=_PUMPS,
        unit="kW",
        inputs=(_LIQUID, _SUCTION, _DISCHARGE, _DENSITY_INPUT),
        constants=(_IF_MASS_FLOW,),
        runs_on="flow",
        compute=_pump_power,
        help="The power the pump gives to the liquid.",
    ),
    Formula(
        code="pump_efficiency",
        name="Pump efficiency",
        group="pump",
        types=_PUMPS,
        unit="%",
        inputs=(
            _LIQUID,
            _SUCTION,
            _DISCHARGE,
            Input("power", "Shaft or motor power", {"power": "kW"}, ("motor_power",)),
            _DENSITY_INPUT,
        ),
        constants=(
            Constant(
                "motor_efficiency",
                "Motor efficiency",
                "%",
                50.0,
                100.0,
                help="100 when the shaft power is measured.",
            ),
            _IF_MASS_FLOW,
        ),
        runs_on="flow",
        compute=_pump_efficiency,
        possible=(0.0, 150.0),
        range=(0.0, 100.0),
        role="pump_efficiency",
        help="Hydraulic power over shaft power.",
    ),
    Formula(
        code="pump_head_deviation",
        name="Head against the design curve",
        group="pump",
        types=_PUMPS,
        unit="%",
        inputs=(
            Input("head", "Differential head", {"length": "m"}, ("differential_head",)),
            _LIQUID,
            _SPEED,
            _DENSITY_INPUT,
        ),
        constants=(
            Curve("curve", "Design curve", "Flow", "m³/h", "Head", "m"),
            _DESIGN_SPEED,
            _IF_MASS_FLOW,
        ),
        runs_on="flow",
        compute=_head_deviation,
        possible=(-100.0, 100.0),
        range=(-100.0, 100.0),
        help="In per cent of the head the curve gives at the same flow.",
    ),
    Formula(
        code="pump_efficiency_deviation",
        name="Efficiency against the design curve",
        group="pump",
        types=_PUMPS,
        unit="%",
        inputs=(
            Input("efficiency", "Pump efficiency", {"fraction": "%"}, ("pump_efficiency",)),
            _LIQUID,
            _SPEED,
            _DENSITY_INPUT,
        ),
        constants=(
            Curve("curve", "Design curve", "Flow", "m³/h", "Efficiency", "%"),
            _DESIGN_SPEED,
            _IF_MASS_FLOW,
        ),
        runs_on="flow",
        compute=_efficiency_deviation,
        possible=(-100.0, 100.0),
        range=(-100.0, 100.0),
        help="In percentage points from what the curve gives at the same flow.",
    ),
    Formula(
        code="compressor_exponent",
        name="Polytropic exponent",
        group="compressor",
        types=_COMPRESSORS,
        unit="ratio",
        inputs=_GAS_STATE,
        constants=(_BOTH,),
        runs_on="running",
        compute=_exponent,
        possible=(1.0, 10.0),
        help="n of the path from suction to discharge; it rises as efficiency falls.",
    ),
    Formula(
        code="compressor_head",
        name="Polytropic head",
        group="compressor",
        types=_COMPRESSORS,
        unit="kJ/kg",
        inputs=_GAS_STATE,
        constants=(_MOLAR_MASS, _COMPRESSIBILITY, _BOTH),
        runs_on="running",
        compute=_polytropic_head,
        help="The work done on each kilogram of gas along the polytropic path.",
    ),
    Formula(
        code="compressor_efficiency",
        name="Polytropic efficiency",
        group="compressor",
        types=_COMPRESSORS,
        unit="%",
        inputs=_GAS_STATE,
        constants=(_HEAT_RATIO, _BOTH),
        runs_on="running",
        compute=_polytropic_efficiency,
        possible=(0.0, 150.0),
        range=(0.0, 100.0),
        role="polytropic_efficiency",
        help="From pressures and temperatures, without cooling between them.",
    ),
    Formula(
        code="heat_duty",
        name="Heat duty",
        group="heat",
        types=_BOILERS,
        unit="kW",
        inputs=(
            Input("flow", "Flow", ANY_FLOW),
            Input("inlet_temp", "Inlet temperature", TEMPERATURE, ("gas_inlet_temp",)),
            Input("outlet_temp", "Outlet temperature", TEMPERATURE, ("gas_outlet_temp",)),
            _DENSITY_INPUT,
        ),
        constants=(_HEAT_CAPACITY, _STREAM_DENSITY),
        runs_on="flow",
        compute=_heat_duty,
        help="The heat one stream gives up or takes up.",
    ),
    Formula(
        code="exchanger_ua",
        name="Heat transfer UA of an exchanger",
        group="heat",
        types=(),
        unit="kW/K",
        inputs=(
            Input("flow", "Flow of one stream", ANY_FLOW),
            Input("hot_inlet", "Hot inlet temperature", TEMPERATURE),
            Input("hot_outlet", "Hot outlet temperature", TEMPERATURE),
            Input("cold_inlet", "Cold inlet temperature", TEMPERATURE),
            Input("cold_outlet", "Cold outlet temperature", TEMPERATURE),
            _DENSITY_INPUT,
        ),
        constants=(
            Choice("stream", "The flow is of", (("hot", "Hot stream"), ("cold", "Cold stream"))),
            Choice(
                "arrangement",
                "Arrangement",
                (("counter", "Counter-flow"), ("parallel", "Parallel flow")),
            ),
            Constant(
                "correction",
                "Correction factor F",
                "",
                0.5,
                1.0,
                1.0,
                help="For several passes or cross-flow; 1 for pure counter-flow.",
            ),
            _HEAT_CAPACITY,
            _STREAM_DENSITY,
        ),
        runs_on="flow",
        compute=_exchanger_ua,
        role="heat_transfer",
        help="Duty over the log mean temperature difference; it falls with fouling.",
    ),
    Formula(
        code="boiler_ua",
        name="Heat transfer UA of a boiler",
        group="heat",
        types=_BOILERS,
        unit="kW/K",
        inputs=(
            Input("flow", "Steam flow", {"mass_flow": "kg/h"}, ("steam_flow",)),
            Input("gas_inlet", "Gas inlet temperature", TEMPERATURE, ("gas_inlet_temp",)),
            Input("gas_outlet", "Gas outlet temperature", TEMPERATURE, ("gas_outlet_temp",)),
            Input("steam_pressure", "Steam pressure", PRESSURE, ("steam_pressure",)),
        ),
        constants=(
            Constant(
                "heat_per_kg",
                "Heat taken up by the steam",
                "kJ/kg",
                100.0,
                4000.0,
                help="Enthalpy of the steam less that of the feedwater.",
            ),
            _atmosphere("steam_pressure"),
        ),
        runs_on="flow",
        compute=_boiler_ua,
        role="heat_transfer",
        help="Duty from the steam flow over the log mean difference to the boiling water.",
    ),
    Formula(
        code="valve_liquid",
        name="Flow coefficient, liquid",
        group="valve",
        types=_VALVES,
        unit="Kv",
        inputs=(
            Input("flow", "Flow", LIQUID_FLOW, ("process_value", "flow")),
            _BEFORE,
            _AFTER,
            _DENSITY_INPUT,
        ),
        constants=(
            _DENSITY,
            _VALVE_ATMOSPHERE,
            Constant(
                "recovery_factor",
                "Pressure recovery FL",
                "",
                0.3,
                1.0,
                required=False,
                help="With both pressures below it limits the drop where the liquid flashes.",
            ),
            Constant("vapour_pressure", "Vapour pressure", "bara", 0.0001, 200.0, required=False),
            Constant("critical_pressure", "Critical pressure", "bara", 1.0, 400.0, required=False),
        ),
        runs_on="flow",
        compute=_liquid_coefficient,
        role="flow_coefficient",
        help="Kv from flow and pressure drop.",
    ),
    Formula(
        code="valve_gas",
        name="Flow coefficient, gas or steam",
        group="valve",
        types=_VALVES,
        unit="Kv",
        inputs=(
            Input("flow", "Flow", GAS_FLOW, ("process_value", "suction_flow")),
            _BEFORE,
            _AFTER,
            Input("inlet_temp", "Temperature before the valve", TEMPERATURE),
        ),
        constants=(
            _MOLAR_MASS,
            _HEAT_RATIO,
            _COMPRESSIBILITY,
            Constant("critical_ratio", "Critical pressure ratio xT", "", 0.1, 1.0, 0.7),
            _VALVE_ATMOSPHERE,
        ),
        runs_on="flow",
        compute=_gas_coefficient,
        role="flow_coefficient",
        help="Kv with the flow limited at the critical pressure ratio.",
    ),
    Formula(
        code="valve_deviation",
        name="Flow coefficient against the characteristic",
        group="valve",
        types=_VALVES,
        unit="%",
        inputs=(
            Input(
                "coefficient",
                "Flow coefficient",
                {"flow_coefficient": "Kv"},
                ("flow_coefficient",),
            ),
            Input("opening", "Opening", {"fraction": "%"}, ("valve_travel", "controller_output")),
        ),
        constants=(Curve("curve", "Characteristic", "Opening", "%", "Kv", "Kv"),),
        runs_on="opening",
        compute=_coefficient_deviation,
        possible=(-100.0, 1000.0),
        range=(-100.0, 200.0),
        help="In per cent of the coefficient the valve should have at the same opening.",
    ),
)

_BY_CODE = {f.code: f for f in FORMULAS}


def get_formula(code: str) -> Formula:
    try:
        return _BY_CODE[code]
    except KeyError:
        raise CalculationError(f"There is no formula {code!r}") from None
