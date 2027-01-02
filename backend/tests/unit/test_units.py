"""Units of measure: spellings, quantities and conversions (data governance G4)."""

from __future__ import annotations

import pytest

from pmp.registry import QUANTITIES, UNITS, RegistryError, conversion, find_unit, units_of
from pmp.registry.units import ANY_QUANTITY, convert, measures, require_unit


def test_every_unit_has_one_symbol_and_a_known_quantity() -> None:
    symbols = [u.symbol for u in UNITS]
    assert len(symbols) == len(set(symbols))
    assert {u.quantity for u in UNITS} <= {q.code for q in QUANTITIES}
    assert all(units_of(q.code) for q in QUANTITIES)


@pytest.mark.parametrize(
    ("spelling", "symbol", "quantity"),
    [
        ("°C", "°C", "temperature"),
        ("degC", "°C", "temperature"),
        ("m3/h", "m³/h", "volume_flow"),
        ("kNm3/h", "kNm³/h", "standard_volume_flow"),
        ("t/h", "t/h", "mass_flow"),
        ("BARG", "barg", "pressure_gauge"),
        ("bar", "bar", "pressure_difference"),
        ("um", "µm", "length"),
        ("RPM", "rpm", "rotational_speed"),
        ("deg", "deg", "angle"),
    ],
)
def test_spellings_resolve_to_one_canonical_unit(spelling: str, symbol: str, quantity: str) -> None:
    unit = find_unit(spelling)
    assert unit is not None
    assert (unit.symbol, unit.quantity) == (symbol, quantity)


def test_a_role_may_leave_the_quantity_to_the_loop() -> None:
    bar, percent = require_unit("barg"), require_unit("%")
    assert measures(bar, "pressure_gauge")
    assert not measures(bar, "ratio")
    assert measures(bar, ANY_QUANTITY)
    assert measures(percent, ANY_QUANTITY)


def test_gibberish_is_not_a_unit() -> None:
    assert find_unit("asdf") is None
    with pytest.raises(RegistryError, match="not a known unit"):
        require_unit("u")


def test_units_of_one_quantity_convert() -> None:
    c, f, barg, psig = (require_unit(x) for x in ("°C", "°F", "barg", "psig"))
    assert convert(100.0, c, f) == pytest.approx(212.0)
    assert convert(1.0, barg, psig) == pytest.approx(14.5038, abs=1e-3)
    scale, offset = conversion(f, c)
    assert (scale, offset) == pytest.approx((5 / 9, -160 / 9))


def test_a_standard_cubic_metre_of_gas_is_less_gas_than_a_normal_one() -> None:
    normal, standard, mmscfd = (require_unit(x) for x in ("Nm³/h", "Sm³/h", "MMSCFD"))
    assert convert(1.0, standard, normal) == pytest.approx(273.15 / 288.15, rel=1e-3)
    assert convert(1.0, mmscfd, standard) == pytest.approx(1177.17)


def test_different_quantities_do_not_convert() -> None:
    barg, bara = require_unit("barg"), require_unit("bara")
    with pytest.raises(RegistryError):
        convert(1.0, barg, bara)  # gauge to absolute needs the local atmosphere
