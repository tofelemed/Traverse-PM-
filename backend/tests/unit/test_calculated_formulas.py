"""The formulas of calculated values, each against a published worked example.

Sources
  BEE      Bureau of Energy Efficiency (India), Energy Performance Assessment for Equipment
           and Utility Systems (Guide Book 4), chapter 7, example 7.4.7
  Fisher   Emerson/Fisher Catalog 12, section 2, sizing problems (June 2017)
  Purdue   ME 20000, example COE_56 (polytropic compression of air)
  Sarathy  V. Sarathy, Gas compressor calculations tutorial
  Shih     C. Shih, FAMU-FSU, lecture notes on polytropic efficiency
  Cengel   Y. Cengel, Introduction to Thermodynamics and Heat Transfer, 2nd ed.,
           problems 16-44 and 16-51
  IAPWS    IAPWS-IF97, table 35 (saturation temperature)
"""

from __future__ import annotations

from collections.abc import Mapping

import numpy as np
import pytest

from pmp.calculated.domain import (
    CalculationError,
    Constant,
    Curve,
    InputTag,
    calculate,
    check_setup,
)
from pmp.calculated.formulas import FORMULAS, get_formula, saturation_temperature
from pmp.registry import conversion, find_unit, units_of

type Quantities = Mapping[str, tuple[float, str]]


def _result(code: str, inputs: Quantities, **constants: object) -> float:
    formula = get_formula(code)
    values = {k: np.array([v]) for k, (v, _) in inputs.items()}
    tags = {k: InputTag(f"{k}.PV", unit) for k, (_, unit) in inputs.items()}
    checked = check_setup(formula, tags, {"running_above": 0.0, **constants})
    units = {k: unit for k, (_, unit) in inputs.items()}
    return float(calculate(formula, units, checked, values)[0])


# ---------------------------------------------------------------- pumps

# BEE: 0.40 m³/s of water of 996 kg/m³ from 1 m to 55 m; the motor takes 325 kW at 88 %.
RISE = 996 * 9.80665 * 54 / 1e5  # bar
WATER_PUMP: dict[str, tuple[float, str]] = {
    "flow": (1440.0, "m³/h"),
    "suction_pressure": (0.1, "barg"),
    "discharge_pressure": (0.1 + RISE, "barg"),
}


def test_pump_hydraulic_power_and_efficiency_as_in_bee() -> None:
    assert _result("pump_hydraulic_power", WATER_PUMP) == pytest.approx(211, abs=0.5)
    efficiency = _result(
        "pump_efficiency", {**WATER_PUMP, "power": (325, "kW")}, motor_efficiency=88.0
    )
    assert efficiency == pytest.approx(74, abs=0.5)


def test_pump_head_is_the_height_of_the_liquid() -> None:
    inputs = {k: v for k, v in WATER_PUMP.items() if k != "flow"} | {"running": (30.0, "A")}
    assert _result("pump_head", inputs, density=996.0) == pytest.approx(54, abs=0.01)
    measured = {**inputs, "density": (498.0, "kg/m³")}
    assert _result("pump_head", measured, density=996.0) == pytest.approx(108, abs=0.01)


CURVE = [[0, 60], [100, 50], [200, 30]]


def test_pump_against_its_design_curve() -> None:
    flow = (150.0, "m³/h")  # the curve gives 40
    assert _result(
        "pump_head_deviation", {"head": (36.0, "m"), "flow": flow}, curve=CURVE
    ) == pytest.approx(-10)
    assert _result(
        "pump_efficiency_deviation", {"efficiency": (36.0, "%"), "flow": flow}, curve=CURVE
    ) == pytest.approx(-4)


def test_a_pump_at_half_speed_is_on_its_curve_by_the_affinity_laws() -> None:
    at_half = {"head": (12.5, "m"), "flow": (50.0, "m³/h"), "speed": (1490.0, "rpm")}
    assert _result("pump_head_deviation", at_half, curve=CURVE, design_speed=2980.0) == (
        pytest.approx(0)
    )


def test_nothing_is_said_beyond_the_design_curve() -> None:
    beyond = {"head": (20.0, "m"), "flow": (201.0, "m³/h")}
    assert np.isnan(_result("pump_head_deviation", beyond, curve=CURVE))


# ---------------------------------------------------------------- compressors

AIR: dict[str, tuple[float, str]] = {  # Purdue
    "suction_pressure": (15.0, "psia"),
    "discharge_pressure": (75.0, "psia"),
    "suction_temp": (60.0, "°F"),
    "discharge_temp": (294.0, "°F"),
    "running": (1.0, "A"),
}
GAS: dict[str, tuple[float, str]] = {  # Sarathy
    "suction_pressure": (1.23, "bara"),
    "discharge_pressure": (3.7, "bara"),
    "suction_temp": (25.0, "°C"),
    "discharge_temp": (131.2, "°C"),
    "running": (1.0, "A"),
}


def test_polytropic_exponent_as_in_purdue_and_sarathy() -> None:
    assert _result("compressor_exponent", AIR) == pytest.approx(1.30, abs=0.005)
    assert _result("compressor_exponent", GAS) == pytest.approx(1.383, abs=0.002)


def test_polytropic_head_as_in_sarathy() -> None:
    head = _result("compressor_head", GAS, molar_mass=18.38, compressibility=0.9964)
    assert head == pytest.approx(172.92, rel=0.002)


def test_polytropic_efficiency_as_in_shih() -> None:
    """Pressure ratio 20, k 1.4: 95 % polytropic is 93 % isentropic."""
    isentropic_rise = 20 ** (0.4 / 1.4) - 1
    state = {
        **AIR,
        "suction_pressure": (1.0, "bara"),
        "discharge_pressure": (20.0, "bara"),
        "suction_temp": (300.0, "K"),
        "discharge_temp": (300 * (1 + isentropic_rise / 0.93), "K"),
    }
    assert _result("compressor_efficiency", state, heat_capacity_ratio=1.4) == (
        pytest.approx(95, abs=0.5)
    )


def test_gauge_pressures_need_the_atmosphere_of_the_site() -> None:
    gauge = {
        **GAS,
        "suction_pressure": (1.23 - 0.9, "barg"),
        "discharge_pressure": (3.7 - 0.9, "barg"),
    }
    assert _result("compressor_exponent", gauge, atmospheric_pressure=0.9) == pytest.approx(
        _result("compressor_exponent", GAS)
    )
    with pytest.raises(CalculationError, match="Atmospheric pressure"):
        _result("compressor_exponent", gauge)


# ---------------------------------------------------------------- heat

GLYCOL = {"flow": (3.5 * 3600, "kg/h"), "heat_capacity": 2.56}


def test_heat_duty_as_in_cengel_16_51() -> None:
    duty = _result(
        "heat_duty",
        {"flow": (12.6, "t/h"), "inlet_temp": (80.0, "°C"), "outlet_temp": (40.0, "°C")},
        heat_capacity=2.56,
    )
    assert duty == pytest.approx(358.4)


@pytest.mark.parametrize(
    ("flow", "heat", "ends", "expected"),
    [
        # 16-51: glycol 80 to 40, water 20 to 55 °C; U 0.25 kW/(m²·K) on 64.0 m²
        (3.5, 2.56, (80.0, 40.0, 20.0, 55.0), 0.25 * 64.0),
        # 16-44: 0.2 kg/s from 150 to 40, water 10 to 87.2 °C: 48.4 kW over 44.4 K
        (0.2, 2.2, (150.0, 40.0, 10.0, 87.2), 48.4 / 44.4),
    ],
)
def test_heat_transfer_as_in_cengel(
    flow: float, heat: float, ends: tuple[float, float, float, float], expected: float
) -> None:
    names = ("hot_inlet", "hot_outlet", "cold_inlet", "cold_outlet")
    inputs = {n: (t, "°C") for n, t in zip(names, ends, strict=True)}
    ua = _result(
        "exchanger_ua",
        {"flow": (flow, "kg/s"), **inputs},
        heat_capacity=heat,
        stream="hot",
        arrangement="counter",
        correction=1.0,
    )
    assert ua == pytest.approx(expected, rel=0.005)


def test_equal_differences_at_both_ends_are_their_own_mean() -> None:
    inputs = {
        "flow": (3600.0, "kg/h"),
        "hot_inlet": (80.0, "°C"),
        "hot_outlet": (60.0, "°C"),
        "cold_inlet": (40.0, "°C"),
        "cold_outlet": (60.0, "°C"),
    }
    options = {"heat_capacity": 4.0, "stream": "hot", "arrangement": "counter", "correction": 1.0}
    assert _result("exchanger_ua", inputs, **options) == pytest.approx(80 / 20)
    crossed = {**inputs, "cold_outlet": (85.0, "°C")}
    assert np.isnan(_result("exchanger_ua", crossed, **options))


def test_steam_boils_where_iapws_says() -> None:
    found = saturation_temperature(np.array([1.0, 10.0, 100.0]))
    assert found == pytest.approx([372.755919, 453.035632, 584.149488], abs=1e-5)


def test_heat_transfer_of_a_boiler_agrees_with_its_gas_side() -> None:
    """Against a constant temperature, UA is also the gas's heat flow per kelvin times
    ln((in - boiling)/(out - boiling)), which needs no steam flow."""
    boiling = float(saturation_temperature(np.array([41.013]))[0]) - 273.15
    gas_heat_flow = 30.0  # kW/K
    steam = gas_heat_flow * (900 - 300) / 2000 * 3.6  # t/h at 2000 kJ/kg
    ua = _result(
        "boiler_ua",
        {
            "flow": (steam, "t/h"),
            "gas_inlet": (900.0, "°C"),
            "gas_outlet": (300.0, "°C"),
            "steam_pressure": (40.0, "barg"),
        },
        heat_per_kg=2000.0,
        atmospheric_pressure=1.013,
    )
    assert ua == pytest.approx(gas_heat_flow * np.log((900 - boiling) / (300 - boiling)))


# ---------------------------------------------------------------- control valves (Kv = 0.865 Cv)


@pytest.mark.parametrize(
    ("flow", "before", "after", "gravity", "limits", "cv"),
    [
        # Problem 1: liquid propane, 800 gpm, 25 psi; 125.7 with fittings of Fp 0.90
        ((800.0, "gpm"), (314.7, "psia"), (289.7, "psia"), 0.50, {}, 125.7 * 0.90),
        # Problem 2: refrigerant, choked at 248.4 psi
        (
            (2200.0, "gpm"),
            (389.7, "psia"),
            (114.7, "psia"),
            0.93,
            {
                "recovery_factor": 0.84,
                "vapour_pressure": 41.9 * 0.06894757,
                "critical_pressure": 616.3 * 0.06894757,
            },
            134.6,
        ),
        # Problem 3: 300 m³/h from 8.01 to 6.01 bar
        ((300.0, "m³/h"), (8.01, "bara"), (6.01, "bara"), 0.908, {}, 234.0),
    ],
)
def test_liquid_valve_as_in_fisher(
    flow: tuple[float, str],
    before: tuple[float, str],
    after: tuple[float, str],
    gravity: float,
    limits: dict[str, float],
    cv: float,
) -> None:
    inputs = {"flow": flow, "inlet_pressure": before, "outlet_pressure": after}
    kv = _result("valve_liquid", inputs, density=gravity * 999, **limits)
    assert kv == pytest.approx(0.865 * cv, rel=0.005)


def test_gas_valve_as_in_fisher() -> None:
    """Gas problem 1: 6 million scfh of natural gas, choked."""
    kg_per_hour = 6.0e6 / 379.49 * 17.38 * 0.45359237  # a lb-mol is 379.49 ft³ at 60 °F
    gas = {
        "flow": (kg_per_hour, "kg/h"),
        "inlet_pressure": (214.7, "psia"),
        "outlet_pressure": (64.7, "psia"),
        "inlet_temp": (60.0, "°F"),
    }
    constants = {
        "molar_mass": 17.38,
        "heat_capacity_ratio": 1.31,
        "compressibility": 1.0,
        "critical_ratio": 0.328,
    }
    assert _result("valve_gas", gas, **constants) == pytest.approx(0.865 * 980, rel=0.01)
    lower = {**gas, "outlet_pressure": (14.7, "psia")}  # choked: the same flow and Kv
    assert _result("valve_gas", lower, **constants) == _result("valve_gas", gas, **constants)
    day = {**gas, "flow": (144.0, "MMSCFD")}
    assert _result("valve_gas", day, **constants) == pytest.approx(0.865 * 980, rel=0.01)


def test_the_same_gas_in_normal_and_standard_units_gives_the_same_result() -> None:
    """A kmol an hour of air, as each unit gives it and with the density there."""
    flows = {
        "Nm³/h": (22.414, 1.292),
        "Sm³/h": (23.645, 1.225),
        "MMSCFD": (23.645 / 1177.17, 1.225),
    }
    temperatures = {"inlet_temp": (200.0, "°C"), "outlet_temp": (100.0, "°C")}
    duty = 28.96 / 3600 * 100  # kW: kg/h, K and 1 kJ/(kg·K)
    for unit, (flow, density) in flows.items():
        inputs = {"flow": (flow, unit), **temperatures}
        found = _result("heat_duty", inputs, density=density, heat_capacity=1.0)
        assert found == pytest.approx(duty, rel=1e-3)
    valve = {
        "inlet_pressure": (12.0, "bara"), "outlet_pressure": (8.0, "bara"),
        "inlet_temp": (30.0, "°C"),
    }  # fmt: skip
    air = {
        "molar_mass": 28.96, "heat_capacity_ratio": 1.4, "compressibility": 1.0,
        "critical_ratio": 0.7,
    }  # fmt: skip
    mass = _result("valve_gas", {**valve, "flow": (28.96, "kg/h")}, **air)
    for unit, (flow, _) in flows.items():
        assert _result("valve_gas", {**valve, "flow": (flow, unit)}, **air) == pytest.approx(mass)


def test_steam_valve_as_in_fisher() -> None:
    """Steam problem 2: 125 000 lb/h at 514.7 psia and 1.0434 lb/ft³, x 0.49, expansion
    factor 0.73; 176 with fittings of Fp 0.95. The density gives Z."""
    molar_mass, temperature = 18.015, 533.15
    ideal = 514.7 * 6.894757 * molar_mass / (8.314462 * temperature)
    kv = _result(
        "valve_gas",
        {
            "flow": (125_000.0, "lb/h"),
            "inlet_pressure": (514.7, "psia"),
            "outlet_pressure": (514.7 * 0.51, "psia"),
            "inlet_temp": (temperature, "K"),
        },
        molar_mass=molar_mass,
        heat_capacity_ratio=1.28,
        compressibility=ideal / (1.0434 * 16.018463),
        critical_ratio=0.49 / (3 * (1 - 0.73) * 1.28 / 1.4),
    )
    assert kv == pytest.approx(0.865 * 176 * 0.95, rel=0.01)


def test_valve_against_its_characteristic() -> None:
    inputs = {"coefficient": (60.0, "Kv"), "opening": (50.0, "%")}
    curve = [[0, 0], [40, 40], [60, 60], [100, 100]]
    assert _result("valve_deviation", inputs, curve=curve) == pytest.approx(20)


# ---------------------------------------------------------------- dimensions

TYPICAL: dict[str, tuple[float, str]] = {
    "suction_pressure": (2.0, "barg"),
    "discharge_pressure": (9.0, "barg"),
    "running": (60.0, "A"),
    "density": (870.0, "kg/m³"),
    "power": (75.0, "kW"),
    "head": (80.0, "m"),
    "speed": (2900.0, "rpm"),
    "efficiency": (70.0, "%"),
    "suction_temp": (30.0, "°C"),
    "discharge_temp": (150.0, "°C"),
    "inlet_temp": (200.0, "°C"),
    "outlet_temp": (120.0, "°C"),
    "hot_inlet": (150.0, "°C"),
    "hot_outlet": (90.0, "°C"),
    "cold_inlet": (30.0, "°C"),
    "cold_outlet": (70.0, "°C"),
    "gas_inlet": (700.0, "°C"),
    "gas_outlet": (320.0, "°C"),
    "steam_pressure": (40.0, "barg"),
    "inlet_pressure": (12.0, "barg"),
    "outlet_pressure": (8.0, "barg"),
    "coefficient": (50.0, "Kv"),
    "opening": (50.0, "%"),
}


def _setup(code: str) -> tuple[dict[str, tuple[float, str]], dict[str, object]]:
    formula = get_formula(code)
    inputs = dict(TYPICAL)
    inputs["flow"] = (140.0, "m³/h") if "volume_flow" in _flow_units(code) else (20.0, "t/h")
    constants: dict[str, object] = {}
    for c in formula.constants:
        if isinstance(c, Curve):
            constants[c.key] = [[0, 100], [50, 90], [300, 20]]
        elif isinstance(c, Constant):
            constants[c.key] = c.default or max(c.low, min(c.high, (c.low * c.high) ** 0.5))
        else:
            constants[c.key] = c.options[0][0]
    return {i.key: inputs[i.key] for i in formula.inputs}, constants


def _flow_units(code: str) -> Mapping[str, str]:
    return next((i.units for i in get_formula(code).inputs if i.key == "flow"), {})


@pytest.mark.parametrize("code", [f.code for f in FORMULAS])
def test_the_result_does_not_depend_on_the_units_of_the_inputs(code: str) -> None:
    inputs, constants = _setup(code)
    expected = _result(code, inputs, **constants)
    assert np.isfinite(expected)
    for key, (value, symbol) in inputs.items():
        unit = find_unit(symbol)
        assert unit is not None
        for other in units_of(unit.quantity):
            scale, offset = conversion(unit, other)
            again = {**inputs, key: (value * scale + offset, other.symbol)}
            assert _result(code, again, **constants) == pytest.approx(expected, rel=1e-6)


@pytest.mark.parametrize(
    ("code", "key", "power"),  # the result goes with this power of the input
    [
        ("pump_head", "density", -1),
        ("pump_hydraulic_power", "flow", 1),
        ("pump_efficiency", "power", -1),
        ("heat_duty", "flow", 1),
        ("exchanger_ua", "flow", 1),
        ("boiler_ua", "flow", 1),
        ("valve_liquid", "flow", 1),
        ("valve_liquid", "density", 0.5),
        ("valve_gas", "flow", 1),
    ],
)
def test_each_result_grows_with_its_inputs_as_its_dimension_says(
    code: str, key: str, power: float
) -> None:
    inputs, constants = _setup(code)
    value, unit = inputs[key]
    doubled = {**inputs, key: (1.1 * value, unit)}
    ratio = _result(code, doubled, **constants) / _result(code, inputs, **constants)
    assert ratio == pytest.approx(1.1**power)


def test_result_units_and_inputs_are_known_to_the_register() -> None:
    assert len({f.code for f in FORMULAS}) == len(FORMULAS)
    for formula in FORMULAS:
        assert find_unit(formula.unit) is not None, formula.code
        assert formula.runs_on in {i.key for i in formula.inputs}
        for i in formula.inputs:
            for quantity, symbol in i.units.items():
                unit = find_unit(symbol)
                assert unit is not None
                assert unit.quantity == quantity


# ---------------------------------------------------------------- what is refused


def _check(code: str, units: Mapping[str, str], **constants: object) -> dict[str, object]:
    tags = {k: InputTag(f"{k}.PV", unit) for k, unit in units.items()}
    return dict(check_setup(get_formula(code), tags, {"running_above": 1.0, **constants}))


PUMP_UNITS = {
    "flow": "m³/h",
    "suction_pressure": "barg",
    "discharge_pressure": "barg",
    "power": "kW",
}


@pytest.mark.parametrize(
    ("units", "says"),
    [
        ({"power": "A"}, "power.PV is in A"),
        ({"flow": "furlong"}, "'furlong' of flow.PV is not known"),
        ({"flow": "Nm³/h"}, "flow.PV is in Nm³/h"),
        ({"suction_pressure": "bar"}, "a pressure difference"),
        ({"suction_pressure": "bara"}, "both"),
    ],
)
def test_a_unit_that_cannot_be_used_is_named(units: dict[str, str], says: str) -> None:
    with pytest.raises(CalculationError) as refused:
        _check("pump_efficiency", {**PUMP_UNITS, **units}, motor_efficiency=95.0)
    assert says in str(refused.value)


@pytest.mark.parametrize(
    ("code", "units", "constants", "says"),
    [
        ("pump_efficiency", PUMP_UNITS, {}, "Motor efficiency"),
        ("pump_efficiency", PUMP_UNITS, {"motor_efficiency": 120.0}, "from 50 to 100"),
        ("pump_efficiency", PUMP_UNITS, {"motor_efficiency": float("nan")}, "number"),
        ("pump_efficiency", {**PUMP_UNITS, "flow": "t/h"}, {"motor_efficiency": 95}, "Density"),
        ("pump_efficiency", {"flow": "m³/h"}, {"motor_efficiency": 95}, "choose a tag"),
        ("valve_deviation", {"coefficient": "Kv", "opening": "%"}, {"curve": [[1, 1]]}, "points"),
        (
            "valve_deviation",
            {"coefficient": "Kv", "opening": "%"},
            {"curve": [[10, 1], [10, 2]]},
            "rise",
        ),
        (
            "valve_liquid",
            {"flow": "m³/h", "inlet_pressure": "bara", "outlet_pressure": "bara"},
            {"density": 900, "recovery_factor": 0.9},
            "Vapour pressure",
        ),
    ],
)
def test_constants_are_checked(
    code: str, units: dict[str, str], constants: dict[str, object], says: str
) -> None:
    with pytest.raises(CalculationError) as refused:
        _check(code, units, **constants)
    assert says in str(refused.value)


def test_constants_that_are_not_needed_are_dropped() -> None:
    kept = _check("pump_efficiency", PUMP_UNITS, motor_efficiency=95.0, density=990.0, other=1.0)
    assert set(kept) == {"motor_efficiency", "running_above"}


# ---------------------------------------------------------------- where there is no value


@pytest.mark.parametrize(
    ("code", "changes"),
    [
        ("pump_efficiency", {"flow": 0.0}),  # stopped: the limit is 1 here
        ("pump_efficiency", {"power": 0.0}),  # division by zero
        ("pump_efficiency", {"power": 1.0}),  # by nearly zero: far over 100 %
        ("pump_efficiency", {"power": float("nan")}),  # no reading
        ("pump_efficiency", {"discharge_pressure": 1.0}),  # below the suction pressure
        ("pump_head", {"running": 0.5}),  # stopped, with the pressure of the header on it
        ("compressor_efficiency", {"running": 0.0}),
        ("compressor_efficiency", {"discharge_pressure": 2.01}),  # no pressure rise
        ("compressor_exponent", {"discharge_temp": 30.5}),  # no temperature rise
        ("compressor_head", {"suction_pressure": -1.5}),  # below a vacuum
        ("exchanger_ua", {"cold_outlet": 149.9}),  # no difference left at one end
        ("exchanger_ua", {"hot_outlet": 155.0}),  # the hot stream warms
        ("valve_liquid", {"outlet_pressure": 11.99}),  # no drop
        ("valve_gas", {"outlet_pressure": 13.0}),
        ("valve_deviation", {"opening": 0.0}),  # shut
    ],
)
def test_no_value_where_it_would_say_nothing(code: str, changes: dict[str, float]) -> None:
    inputs, constants = _setup(code)
    for key, value in changes.items():
        inputs[key] = (value, inputs[key][1])
    assert np.isnan(_result(code, inputs, **{**constants, "running_above": 1.0}))
