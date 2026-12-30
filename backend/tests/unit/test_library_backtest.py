"""Back-testing failure modes: which cycles count and what is reported."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from pmp.diagnostics import Direction, ModeSpec, Symptom
from pmp.evaluation import Event
from pmp.library_backtest import LibraryBacktest, format_backtest, judge_fault
from pmp.modelling import Candidate, Trial
from pmp.modelling.acceptance import DeployableLimits
from pmp.modelling.validation import ProposedLimits

T0 = datetime(2026, 6, 1, tzinfo=UTC)
HOUR = timedelta(hours=1)
WEAR = Event("P-1", T0 + 20 * HOUR, T0 + 60 * HOUR, "wear", failure_mode="wear")
UP = Direction.UP
MODES = [
    ModeSpec("wear", "Wear", (Symptom("vibration", UP, 2), Symptom("temp", UP, 2))),
    ModeSpec("cavitation", "Cavitation", (Symptom("vibration", UP, 1),)),
]
ROLES = {"V": "vibration", "T": "temp", "X": None}


def _trial(vibration: float, temp_from: int) -> Trial:
    """Vibration deviates from hour 30 on, the temperature from `temp_from` on."""
    hours = np.arange(100)
    di = np.where(hours >= 30, 20.0, 2.0)
    di[45] = np.nan  # not scored
    return Trial(
        candidate=Candidate("aakr"),
        asset="P-1",
        limits=ProposedLimits(di_warning=8, di_alert=10),
        deployable=DeployableLimits(di=10, sensors={"V": 5, "T": 5, "X": 5}),
        times=pd.date_range(T0, periods=100, freq="h"),
        di=di,
        sensor_z={
            "V": np.where(hours >= 30, vibration, 0.0),
            "T": np.where(hours >= temp_from, 9.0, 0.0),
            "X": np.zeros(100),
        },
        nrmse=0.02,
        following=0.3,
        spillover=0.1,
        training_s=1.0,
        cycle_ms=0.5,
    )


def test_every_scored_cycle_from_the_first_alert_to_the_end_is_diagnosed() -> None:
    result = judge_fault(_trial(9.0, 47), ROLES, MODES, WEAR)
    # The third cycle over the limit raises, hour 32; hour 45 has no score; 60 is the end.
    assert result.cycles == 28
    # Until hour 46 only the vibration has moved, which cavitation explains completely.
    assert result.first == pytest.approx(14 / 28)
    assert result.among_two == 1.0
    assert result.confused_with == "cavitation"


def test_a_symptom_that_falls_is_not_taken_for_one_that_rises() -> None:
    result = judge_fault(_trial(-9.0, 30), ROLES, MODES, WEAR)
    assert result.first == 1.0


def test_a_fault_without_an_alert_is_reported_as_such() -> None:
    quiet = replace(WEAR, start=T0, end=T0 + 10 * HOUR)
    result = judge_fault(_trial(9.0, 30), ROLES, MODES, quiet)
    assert result.cycles == 0
    text = "\n".join(
        format_backtest(LibraryBacktest((result,), (replace(WEAR, failure_mode="x"),)))
    )
    assert "no alert was raised" in text
    assert "'x' is not in the library" in text
    assert "Mean" not in text
