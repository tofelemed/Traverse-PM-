"""The settling time after a start, on the cycle grid."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from pmp.modelling import ModelError, check_definition
from pmp.modelling.settling import MAX_SETTLE_S, within_settling
from tests.unit.test_model_definitions import GOOD, TAGS

MINUTE = 60 * 1_000_000_000


def _within(outside: str, settle_s: int) -> str:
    """One letter a minute: x outside the mode, . inside."""
    marks = np.array([c == "x" for c in outside])
    grid = np.arange(len(outside), dtype=np.int64) * MINUTE
    return "".join("s" if w else "." for w in within_settling(grid, marks, settle_s))


def test_cycles_soon_after_the_last_one_outside_are_settling() -> None:
    assert _within("..xx......", 180) == "..ssss...."  # 3 minutes after the last x
    assert _within("..x..x....", 180) == "..ssssss.."  # a second stop starts again
    assert _within("..........", 180) == ".........."  # no stop seen: nothing to wait for
    assert _within("x.........", 59) == "s........."


@pytest.mark.parametrize("settle_s", [-1, 1.5, "60", True, MAX_SETTLE_S + 1])
def test_a_settling_time_out_of_range_is_refused(settle_s: object) -> None:
    with pytest.raises(ModelError, match="Settling time"):
        check_definition(replace(GOOD, params={"settle_s": settle_s}), TAGS, {"aakr", "median"})


def test_a_settling_time_needs_a_filter_that_tells_a_start() -> None:
    wanted = replace(GOOD, params={"settle_s": 3600})
    check_definition(wanted, TAGS, {"aakr", "median"})
    with pytest.raises(ModelError, match="operating-mode filter"):
        check_definition(replace(wanted, mode_filters=()), TAGS, {"aakr", "median"})
