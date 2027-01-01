"""What a formula of a calculated value declares, the check of a set-up against it, and the
calculation. Pure arithmetic, no database.

A formula names its inputs (what they may measure and the roles they are found by), the
constants that describe the fluid and the machine, and the unit of the result. Inputs are
converted to one unit per quantity before the formula sees them, and an input in a unit it
cannot use is refused by name.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from itertools import pairwise

import numpy as np
import numpy.typing as npt

from pmp.registry import conversion, find_unit

type Array = npt.NDArray[np.float64]
type Point = tuple[float, float]
type Value = float | str | tuple[Point, ...]

MAX_POINTS = 30
RUNNING_ABOVE = "running_above"  # the limit of a formula's `runs_on`, in the tag's own unit


class CalculationError(ValueError):
    """What was asked for cannot be calculated; the message says why."""


# ---------------------------------------------------------------- what a formula declares


@dataclass(frozen=True)
class Input:
    key: str
    name: str
    units: Mapping[str, str]  # quantity it may measure -> unit the formula calculates in
    roles: tuple[str, ...] = ()  # found by the first of these the equipment has
    required: bool = True


@dataclass(frozen=True)
class Constant:
    key: str
    name: str
    unit: str
    low: float
    high: float
    default: float | None = None
    required: bool = True
    # Needed only when one of these inputs measures one of these quantities.
    when: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    unless: str | None = None  # not needed when this input is given
    with_input: str | None = None  # needed only when this input is given
    help: str = ""


@dataclass(frozen=True)
class Choice:
    """A constant that is one of a few words."""

    key: str
    name: str
    options: tuple[tuple[str, str], ...]  # code, label; the first is the default


@dataclass(frozen=True)
class Curve:
    """A constant that is a line through points, each x higher than the one before."""

    key: str
    name: str
    x_name: str
    x_unit: str
    y_name: str
    y_unit: str


@dataclass(frozen=True)
class Frame:
    """What a formula calculates from: inputs in its own units, one value per time."""

    inputs: Mapping[str, Array]
    units: Mapping[str, str]  # as the tags give them, before the conversion
    constants: Mapping[str, Value]

    def measures(self, key: str, quantity: str) -> bool:
        unit = find_unit(self.units[key])
        return unit is not None and unit.quantity == quantity

    def number(self, key: str) -> float:
        value = self.constants[key]
        assert isinstance(value, int | float)
        return float(value)

    def points(self, key: str) -> tuple[Point, ...]:
        value = self.constants[key]
        assert isinstance(value, tuple)
        return value


@dataclass(frozen=True)
class Formula:
    code: str
    name: str
    group: str
    types: tuple[str, ...]  # equipment types it is meant for
    unit: str
    inputs: tuple[Input, ...]
    runs_on: str  # the input that says whether the machine runs, or the stream flows
    compute: Callable[[Frame], Array]
    constants: tuple[Constant | Choice | Curve, ...] = ()
    # What the result can be at all: outside it an input is wrong, and there is no value.
    possible: tuple[float, float] = (0.0, float("inf"))
    range: tuple[float, float] | None = None  # None: proposed from the results
    role: str | None = None
    help: str = ""

    def input(self, key: str) -> Input:
        return next(i for i in self.inputs if i.key == key)


# ---------------------------------------------------------------- checking a set-up


@dataclass(frozen=True)
class InputTag:
    """The tag chosen for an input, as far as the formula cares."""

    name: str
    unit: str


def _quantity(tag: InputTag) -> str | None:
    unit = find_unit(tag.unit)
    return unit.quantity if unit else None


def _input_problems(formula: Formula, tags: Mapping[str, InputTag]) -> list[str]:
    problems = [
        f"{i.name}: choose a tag" for i in formula.inputs if i.required and i.key not in tags
    ]
    known = {i.key for i in formula.inputs}
    problems += [f"{formula.name} has no input {key!r}" for key in tags if key not in known]
    pressures = set()
    for i in formula.inputs:
        tag = tags.get(i.key)
        if tag is None:
            continue
        quantity = _quantity(tag)
        if quantity is None:
            problems.append(f"{i.name}: the unit {tag.unit!r} of {tag.name} is not known")
        elif quantity not in i.units:
            fit = ", ".join(dict.fromkeys(i.units.values()))
            hint = ""
            if quantity == "pressure_difference" and "pressure_gauge" in i.units:
                hint = f"; {tag.unit} is a pressure difference here"
            problems.append(
                f"{i.name}: {tag.name} is in {tag.unit}, which cannot be used. "
                f"It must convert to {fit}{hint}"
            )
        elif quantity.startswith("pressure_"):
            pressures.add(quantity)
    makes_absolute = any(
        isinstance(c, Constant) and c.key == "atmospheric_pressure" for c in formula.constants
    )
    if len(pressures) > 1 and not makes_absolute:
        problems.append("Both pressures must be gauge, or both absolute")
    return problems


def _needed(constant: Constant, tags: Mapping[str, InputTag]) -> bool:
    if constant.unless is not None and constant.unless in tags:
        return False
    if constant.with_input is not None and constant.with_input not in tags:
        return False
    return not constant.when or any(
        key in tags and _quantity(tags[key]) in quantities
        for key, quantities in constant.when.items()
    )


def _finite(value: object) -> float | None:
    """The number, or None for what is none (true and false are not)."""
    if isinstance(value, bool) or not isinstance(value, int | float) or not np.isfinite(value):
        return None
    return float(value)


def _checked_number(constant: Constant, value: object) -> float:
    number = _finite(value)
    if number is None:
        raise CalculationError(f"{constant.name}: enter a number")
    if not constant.low <= number <= constant.high:
        unit = f" {constant.unit}" if constant.unit else ""
        raise CalculationError(
            f"{constant.name}: must be from {constant.low:g} to {constant.high:g}{unit}"
        )
    return number


def _checked_curve(curve: Curve, value: object) -> tuple[Point, ...]:
    points: list[Point] = []
    for pair in value if isinstance(value, list | tuple) else ():
        if not isinstance(pair, list | tuple) or len(pair) != 2:
            raise CalculationError(f"{curve.name}: each point is two numbers")
        x, y = (_finite(v) for v in pair)
        if x is None or y is None or x < 0 or y < 0:
            raise CalculationError(f"{curve.name}: each point is two numbers, not below zero")
        points.append((x, y))
    if not 2 <= len(points) <= MAX_POINTS:
        raise CalculationError(f"{curve.name}: enter from 2 to {MAX_POINTS} points")
    if any(b[0] <= a[0] for a, b in pairwise(points)):
        raise CalculationError(
            f"{curve.name}: {curve.x_name.lower()} must rise from point to point"
        )
    return tuple(points)


def check_setup(
    formula: Formula, tags: Mapping[str, InputTag], constants: Mapping[str, object]
) -> dict[str, Value]:
    """The constants the formula needs with these inputs, checked; the others are dropped.
    Every problem is named at once."""
    problems = _input_problems(formula, tags)
    checked: dict[str, Value] = {}
    optional: list[str] = []
    for constant in formula.constants:
        value = constants.get(constant.key)
        try:
            if isinstance(constant, Curve):
                checked[constant.key] = _checked_curve(constant, value)
            elif isinstance(constant, Choice):
                if value not in [code for code, _ in constant.options]:
                    raise CalculationError(f"{constant.name}: choose one of the options")
                checked[constant.key] = str(value)
            elif not _needed(constant, tags):
                continue
            elif constant.required or value is not None:
                checked[constant.key] = _checked_number(constant, value)
            else:
                optional.append(constant.name)
        except CalculationError as error:
            problems.append(str(error))
    group = [c for c in formula.constants if isinstance(c, Constant) and not c.required]
    if optional and len(optional) < len(group):
        problems.append(f"Enter {', '.join(optional)} too, or none of them")
    limit = _finite(constants.get(RUNNING_ABOVE))
    if limit is None:
        problems.append(f"{formula.input(formula.runs_on).name}: enter above which it runs")
    else:
        checked[RUNNING_ABOVE] = limit
    if problems:
        raise CalculationError("; ".join(problems))
    return checked


# ---------------------------------------------------------------- calculating


def runs(
    formula: Formula, constants: Mapping[str, Value], values: Mapping[str, Array]
) -> npt.NDArray[np.bool_]:
    """Whether the machine runs, or the stream flows, at each time."""
    limit = constants[RUNNING_ABOVE]
    assert isinstance(limit, int | float)
    return values[formula.runs_on] > limit


def calculate(
    formula: Formula,
    units: Mapping[str, str],
    constants: Mapping[str, Value],
    values: Mapping[str, Array],
) -> Array:
    """The result at each time; NaN where there is none: an input is missing, the machine
    does not run, or the figures cannot be right. `values` are in the tags' own `units`."""
    inputs: dict[str, Array] = {}
    for i in formula.inputs:
        if i.key not in values:
            continue
        unit = find_unit(units[i.key])
        target = find_unit(i.units[unit.quantity]) if unit and unit.quantity in i.units else None
        if unit is None or target is None:
            raise CalculationError(f"{i.name}: the unit {units[i.key]!r} cannot be used")
        scale, offset = conversion(unit, target)
        inputs[i.key] = values[i.key] * scale + offset
    low, high = formula.possible
    with np.errstate(all="ignore"):  # what cannot be calculated is NaN, and dropped here
        result = formula.compute(Frame(inputs, units, constants))
        given = np.all([np.isfinite(v) for v in values.values()], axis=0)
        holds = (
            runs(formula, constants, values)
            & given
            & np.isfinite(result)
            & (result >= low)
            & (result <= high)
        )
    return np.where(holds, result, np.nan)
