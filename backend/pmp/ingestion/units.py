"""Engineering-unit conversions for history imports (import profiles).

A file from another system may record a tag in other units than the registry does (°F
against °C, psi against bar). An import profile names the file's unit per tag and the
value is converted to the tag's registry unit on the way in. Every conversion here is
linear: registry value = file value * scale + offset.

Units are grouped by quantity and defined against one base unit per quantity. Gauge and
absolute pressure are not interchangeable without the atmospheric pressure, so "barg" and
"bara" only convert to themselves (and their own gauge or absolute family).
"""

from __future__ import annotations

import math
import re

# unit -> (quantity, factor to the base unit, offset added after the factor)
_UNITS: dict[str, tuple[str, float, float]] = {
    # temperature, base °C
    "°c": ("temperature", 1.0, 0.0),
    "°f": ("temperature", 5 / 9, -32 * 5 / 9),
    "k": ("temperature", 1.0, -273.15),
    # pressure, base bar (same reference: all gauge or all absolute)
    "bar": ("pressure", 1.0, 0.0),
    "mbar": ("pressure", 1e-3, 0.0),
    "pa": ("pressure", 1e-5, 0.0),
    "kpa": ("pressure", 1e-2, 0.0),
    "mpa": ("pressure", 10.0, 0.0),
    "psi": ("pressure", 0.0689475729, 0.0),
    "kg/cm²": ("pressure", 0.980665, 0.0),
    "barg": ("pressure gauge", 1.0, 0.0),
    "kpag": ("pressure gauge", 1e-2, 0.0),
    "mpag": ("pressure gauge", 10.0, 0.0),
    "psig": ("pressure gauge", 0.0689475729, 0.0),
    "bara": ("pressure absolute", 1.0, 0.0),
    "kpaa": ("pressure absolute", 1e-2, 0.0),
    "psia": ("pressure absolute", 0.0689475729, 0.0),
    # volume flow, base m³/h
    "m³/h": ("volume flow", 1.0, 0.0),
    "m³/s": ("volume flow", 3600.0, 0.0),
    "l/s": ("volume flow", 3.6, 0.0),
    "l/min": ("volume flow", 0.06, 0.0),
    "gpm": ("volume flow", 0.227124707, 0.0),  # US gallons per minute
    "bbl/d": ("volume flow", 0.00662447, 0.0),  # oil barrels per day
    # mass flow, base kg/h
    "kg/h": ("mass flow", 1.0, 0.0),
    "kg/s": ("mass flow", 3600.0, 0.0),
    "t/h": ("mass flow", 1000.0, 0.0),
    "lb/h": ("mass flow", 0.45359237, 0.0),
    # vibration velocity, base mm/s
    "mm/s": ("velocity", 1.0, 0.0),
    "in/s": ("velocity", 25.4, 0.0),
    # displacement, base µm
    "µm": ("displacement", 1.0, 0.0),
    "mm": ("displacement", 1000.0, 0.0),
    "mil": ("displacement", 25.4, 0.0),
    # power, base kW
    "kw": ("power", 1.0, 0.0),
    "w": ("power", 1e-3, 0.0),
    "mw": ("power", 1000.0, 0.0),
    "hp": ("power", 0.745699872, 0.0),
    # current, base A
    "a": ("current", 1.0, 0.0),
    "ma": ("current", 1e-3, 0.0),
    "ka": ("current", 1000.0, 0.0),
    # rotational speed, base rpm
    "rpm": ("speed", 1.0, 0.0),
    "hz": ("speed", 60.0, 0.0),
    # ratio, base %
    "%": ("ratio", 1.0, 0.0),
    "fraction": ("ratio", 100.0, 0.0),
}

_SPELLINGS = {
    "degc": "°c",
    "deg c": "°c",
    "c": "°c",
    "degf": "°f",
    "deg f": "°f",
    "f": "°f",
    "kelvin": "k",
    "m3/h": "m³/h",
    "m3/hr": "m³/h",
    "m³/hr": "m³/h",
    "m3/s": "m³/s",
    "lpm": "l/min",
    "kg/cm2": "kg/cm²",
    "um": "µm",
    "μm": "µm",  # Greek mu
    "micron": "µm",
    "microns": "µm",
    "ips": "in/s",
    "tph": "t/h",
    "pct": "%",
}


class UnitError(ValueError):
    """Two units cannot be converted into each other."""


def normalise_unit(unit: str) -> str:
    """The canonical spelling of a unit ('degF', 'deg F' and '°F' are the same)."""
    text = re.sub(r"\s+", " ", unit.strip().lower())
    return _SPELLINGS.get(text, text)


def known_units() -> list[str]:
    """Every unit a conversion can be made from, in its canonical spelling."""
    return sorted(_UNITS)


def conversion(from_unit: str, to_unit: str) -> tuple[float, float]:
    """(scale, offset) such that to = from * scale + offset."""
    a, b = normalise_unit(from_unit), normalise_unit(to_unit)
    if a == b:
        return 1.0, 0.0
    if a not in _UNITS:
        raise UnitError(f"Unknown unit {from_unit!r}")
    if b not in _UNITS:
        raise UnitError(f"The tag's unit {to_unit!r} has no known conversions")
    qa, fa, oa = _UNITS[a]
    qb, fb, ob = _UNITS[b]
    if qa != qb:
        raise UnitError(f"{from_unit} ({qa}) cannot be converted to {to_unit} ({qb})")
    # base = from * fa + oa;  to = (base - ob) / fb
    return fa / fb, (oa - ob) / fb


def check_scale(scale: float, offset: float) -> None:
    if not (math.isfinite(scale) and math.isfinite(offset)) or scale == 0:
        raise UnitError("A custom conversion needs a non-zero scale and a finite offset")
