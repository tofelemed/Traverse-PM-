"""Units of measure: what a tag or a role may be measured in, grouped by quantity.

A role measures one quantity (temperature, gauge pressure, vibration velocity ...), and a
tag mapped to it must use a unit of that quantity. Units of one quantity convert to each
other (value_in_base = value x factor + offset), so a history file in °F can be loaded into
a °C tag. Gauge and absolute pressure are separate quantities: converting between them
needs the local atmospheric pressure, which PMP does not assume.

A bare "bar" is read as a pressure difference (DP transmitters); gauge and absolute
pressures are written barg and bara, as instrument data sheets do.

Each unit has one canonical symbol, which is what PMP stores and shows; `aliases` are the
spellings accepted on input (historian exports and registry files vary).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from pmp.registry.domain import RegistryError

# The quantity of a role that means the same on every equipment but is measured in whatever
# the process is: the process value of a control loop is a flow here and a pressure there.
ANY_QUANTITY = "any"
# An angle has no up and down: 359° is next to 1°. Nothing that takes a difference from an
# expected value, such as a model or a symptom, may read one.
ANGLE = "angle"
# Volume of a kmol of gas in m³ at 1.01325 bar: normal is at 0 °C, standard at 15 °C (ISO 13443).
NORMAL_MOLAR_VOLUME, STANDARD_MOLAR_VOLUME = 22.414, 23.645


@dataclass(frozen=True)
class Quantity:
    code: str
    name: str


@dataclass(frozen=True)
class Unit:
    symbol: str  # canonical, as stored
    quantity: str
    name: str
    factor: float = 1.0  # base = value x factor + offset
    offset: float = 0.0
    aliases: tuple[str, ...] = field(default=())


QUANTITIES: tuple[Quantity, ...] = (
    Quantity("temperature", "Temperature"),
    Quantity("pressure_gauge", "Pressure, gauge"),
    Quantity("pressure_absolute", "Pressure, absolute"),
    Quantity("pressure_difference", "Pressure difference"),
    Quantity("volume_flow", "Volume flow"),
    Quantity("standard_volume_flow", "Standard volume flow"),
    Quantity("mass_flow", "Mass flow"),
    Quantity("current", "Electric current"),
    Quantity("voltage", "Voltage"),
    Quantity("power", "Power"),
    Quantity("rotational_speed", "Rotational speed"),
    Quantity("vibration_velocity", "Vibration velocity"),
    Quantity("vibration_acceleration", "Vibration acceleration"),
    Quantity("length", "Length: displacement, position, level"),
    Quantity("fraction", "Fraction"),
    Quantity("frequency", "Frequency"),
    Quantity(ANGLE, "Angle"),
    Quantity("density", "Density"),
    Quantity("heat_transfer", "Heat transfer (UA)"),
    Quantity("specific_energy", "Energy per mass"),
    Quantity("flow_coefficient", "Flow coefficient of a valve"),
    Quantity("conductivity", "Conductivity"),
    Quantity("ph", "pH"),
    Quantity("dimensionless", "Count or dimensionless"),
)

UNITS: tuple[Unit, ...] = (
    # temperature, base K
    Unit("°C", "temperature", "degree Celsius", 1.0, 273.15, ("degC", "deg C", "C", "°c", "℃")),
    Unit("°F", "temperature", "degree Fahrenheit", 5 / 9, 255.372222, ("degF", "deg F", "F")),
    Unit("K", "temperature", "kelvin", aliases=("kelvin",)),
    # gauge pressure, base kPa(g)
    Unit("barg", "pressure_gauge", "bar gauge", 100.0, aliases=("bar(g)", "bar g", "BARG")),
    Unit("kPag", "pressure_gauge", "kilopascal gauge", aliases=("kPa(g)", "kpag")),
    Unit("MPag", "pressure_gauge", "megapascal gauge", 1000.0, aliases=("MPa(g)",)),
    Unit("psig", "pressure_gauge", "pound per square inch gauge", 6.894757, aliases=("PSIG",)),
    Unit(
        "kg/cm²g", "pressure_gauge", "kilogram-force per cm² gauge", 98.0665, aliases=("kg/cm2g",)
    ),
    # absolute pressure, base kPa
    Unit("bara", "pressure_absolute", "bar absolute", 100.0, aliases=("bar(a)", "bar a")),
    Unit("kPa", "pressure_absolute", "kilopascal absolute", aliases=("kPa(a)", "kpa")),
    Unit("MPa", "pressure_absolute", "megapascal absolute", 1000.0, aliases=("MPa(a)",)),
    Unit("psia", "pressure_absolute", "pound per square inch absolute", 6.894757),
    Unit("mbara", "pressure_absolute", "millibar absolute", 0.1, aliases=("mbar(a)",)),
    # pressure difference, base kPa
    Unit("bar", "pressure_difference", "bar (difference)", 100.0, aliases=("bard", "bar(d)")),
    Unit("mbar", "pressure_difference", "millibar (difference)", 0.1),
    Unit("kPa(d)", "pressure_difference", "kilopascal (difference)", aliases=("kPad",)),
    Unit("psid", "pressure_difference", "psi (difference)", 6.894757),
    Unit("mmH2O", "pressure_difference", "millimetre of water", 0.00980665, aliases=("mm H2O",)),
    # volume flow, base m³/h
    Unit("m³/h", "volume_flow", "cubic metre per hour", aliases=("m3/h", "m3/hr", "m³/hr")),
    Unit("m³/s", "volume_flow", "cubic metre per second", 3600.0, aliases=("m3/s",)),
    Unit("L/min", "volume_flow", "litre per minute", 0.06, aliases=("l/min", "lpm")),
    Unit("L/s", "volume_flow", "litre per second", 3.6, aliases=("l/s",)),
    Unit("gpm", "volume_flow", "US gallon per minute", 0.2271247, aliases=("USgpm", "GPM")),
    Unit("bbl/d", "volume_flow", "barrel per day", 0.006624471, aliases=("bpd", "BPD")),
    # standard volume flow, base Nm³/h
    Unit("Nm³/h", "standard_volume_flow", "normal cubic metre per hour", aliases=("Nm3/h",)),
    Unit("kNm³/h", "standard_volume_flow", "thousand Nm³ per hour", 1000.0, aliases=("kNm3/h",)),
    Unit(
        "Sm³/h",
        "standard_volume_flow",
        "standard cubic metre per hour",
        NORMAL_MOLAR_VOLUME / STANDARD_MOLAR_VOLUME,
        aliases=("Sm3/h",),
    ),
    Unit(
        "MMSCFD",
        "standard_volume_flow",
        "million standard ft³ per day",
        1177.17 * NORMAL_MOLAR_VOLUME / STANDARD_MOLAR_VOLUME,  # 1177.17 Sm³/h
        aliases=("mmscfd",),
    ),
    # mass flow, base kg/h
    Unit("kg/h", "mass_flow", "kilogram per hour", aliases=("kg/hr",)),
    Unit("kg/s", "mass_flow", "kilogram per second", 3600.0),
    Unit("t/h", "mass_flow", "tonne per hour", 1000.0, aliases=("t/hr", "tph", "TPH")),
    Unit("lb/h", "mass_flow", "pound per hour", 0.4535924, aliases=("lb/hr",)),
    # electrical
    Unit("A", "current", "ampere", aliases=("amp", "amps")),
    Unit("mA", "current", "milliampere", 0.001),
    Unit("V", "voltage", "volt"),
    Unit("kV", "voltage", "kilovolt", 1000.0),
    Unit("kW", "power", "kilowatt"),
    Unit("MW", "power", "megawatt", 1000.0),
    Unit("hp", "power", "horsepower", 0.7456999, aliases=("HP",)),
    # speed and frequency
    Unit("rpm", "rotational_speed", "revolution per minute", aliases=("RPM", "r/min")),
    Unit("Hz", "frequency", "hertz"),
    # no alias: "degrees" alone is as often a temperature
    Unit("deg", ANGLE, "degree of angle"),
    # vibration, base mm/s and m/s²; length (displacement, position, level), base µm
    Unit("mm/s", "vibration_velocity", "millimetre per second", aliases=("mm/sec",)),
    Unit("in/s", "vibration_velocity", "inch per second", 25.4, aliases=("ips", "in/sec")),
    Unit("g", "vibration_acceleration", "standard gravity", 9.80665),
    Unit("m/s²", "vibration_acceleration", "metre per second squared", aliases=("m/s2",)),
    Unit("µm", "length", "micrometre", aliases=("um", "micron", "microns", "μm")),
    Unit("mil", "length", "thousandth of an inch", 25.4, aliases=("mils",)),
    Unit("mm", "length", "millimetre", 1000.0),
    Unit("m", "length", "metre", 1_000_000.0, aliases=("metre",)),
    Unit("in", "length", "inch", 25_400.0, aliases=("inch",)),
    # fractions
    Unit("%", "fraction", "percent", aliases=("pct", "percent")),
    # others
    Unit("kg/m³", "density", "kilogram per cubic metre", aliases=("kg/m3",)),
    Unit("kW/K", "heat_transfer", "kilowatt per kelvin", aliases=("kW/°C",)),
    Unit("kJ/kg", "specific_energy", "kilojoule per kilogram"),
    Unit("Kv", "flow_coefficient", "m³/h of water at a drop of 1 bar"),
    Unit("Cv", "flow_coefficient", "US gpm of water at a drop of 1 psi", 0.865),
    Unit("µS/cm", "conductivity", "microsiemens per centimetre", aliases=("uS/cm",)),
    Unit("pH", "ph", "pH"),
    Unit("count", "dimensionless", "count or ratio", aliases=("-",)),
    Unit("ratio", "dimensionless", "ratio"),
)

QUANTITY_CODES = frozenset(q.code for q in QUANTITIES)
_BY_SYMBOL: dict[str, Unit] = {u.symbol: u for u in UNITS}
_BY_ALIAS: dict[str, Unit] = {}
for _u in UNITS:
    for _spelling in (_u.symbol, *_u.aliases):
        _BY_ALIAS.setdefault(_spelling.strip(), _u)
        _BY_ALIAS.setdefault(_spelling.strip().lower(), _u)


def find_unit(text: str) -> Unit | None:
    """The unit a spelling stands for: exact symbol first, then aliases, then case-blind."""
    spelling = text.strip()
    return _BY_SYMBOL.get(spelling) or _BY_ALIAS.get(spelling) or _BY_ALIAS.get(spelling.lower())


def require_unit(text: str, what: str = "Unit") -> Unit:
    unit = find_unit(text)
    if unit is None:
        raise RegistryError(
            f"{what} {text.strip()!r} is not a known unit of measure; pick one from the units "
            "list (for example °C, barg, m³/h, mm/s)"
        )
    return unit


def require_quantity(code: str) -> str:
    code = code.strip()
    if code not in QUANTITY_CODES and code != ANY_QUANTITY:
        raise RegistryError(f"Quantity {code!r} is not known")
    return code


def measures(unit: Unit, quantity: str) -> bool:
    """Whether a tag in this unit may have a role of this quantity."""
    return quantity in (ANY_QUANTITY, unit.quantity)


def is_angle(unit: str) -> bool:
    found = find_unit(unit)
    return found is not None and found.quantity == ANGLE


def takes_zones(unit: Unit) -> bool:
    """Whether a reading in this unit is a vibration or a shaft displacement, which the zones
    of ISO 20816 judge. Of the lengths, positions and levels are given in mm or m."""
    return unit.quantity in ("vibration_velocity", "vibration_acceleration") or unit.symbol in (
        "µm",
        "mil",
    )


def units_of(quantity: str) -> list[Unit]:
    return [u for u in UNITS if u.quantity == quantity]


def convert(value: float, source: Unit, target: Unit) -> float:
    """`value` in `source` expressed in `target`; both must measure the same quantity."""
    if source.quantity != target.quantity:
        raise RegistryError(f"Cannot convert {source.symbol} to {target.symbol}")
    base = value * source.factor + source.offset
    return (base - target.offset) / target.factor


def conversion(source: Unit, target: Unit) -> tuple[float, float]:
    """(scale, offset) with value_in_target = value_in_source x scale + offset."""
    scale = convert(1.0, source, target) - convert(0.0, source, target)
    return scale, convert(0.0, source, target)
