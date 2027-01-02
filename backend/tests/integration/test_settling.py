"""The settling time after a start: live scoring, a re-score and training leave it out."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta

import pytest
from sqlalchemy import text

from pmp.core import Database
from pmp.modelling import Period, StartupBand, get_model, load_version, settling_at
from pmp.modelling.service import data_sources
from pmp.scoring import RescoreRequest, Scheduler, rescore_period
from pmp.scoring.store import ScoreRecord
from tests.integration.conftest import clear_samples
from tests.integration.stored import stored_scores
from tests.integration.test_scoring_cycle import (  # noqa: F401  (deployed is a fixture)
    LIVE,
    T0,
    Clock,
    _write,
    deployed,
)

pytestmark = pytest.mark.integration

STOPPED = range(5, 10)  # minutes after LIVE; the last one is 9
SETTLED = 19  # ten minutes after the last stopped cycle
REASON = "Settling after a start (10 min)"


def _at(minute: int) -> datetime:
    return LIVE + timedelta(minutes=minute)


@pytest.fixture
def plant(deployed: Database) -> Database:  # noqa: F811
    """A motor that stops for five minutes, and a model that settles for ten."""
    with deployed.session() as s:
        with_settling = """params::jsonb || '{"settle_s": 600}'"""
        s.execute(text(f"UPDATE model_version SET params = ({with_settling})::json"))
        clear_samples(s)
    _write(deployed, T0, 4 * 1440 + 5)
    _write(deployed, _at(5), 5, **{"EQ1.MOTOR": lambda i: 0.0})
    _write(deployed, _at(10), 60)
    return deployed


def _reasons(records: list[ScoreRecord]) -> dict[int, str | None]:
    return {round((r.ts - LIVE) / timedelta(minutes=1)): r.reason for r in records}


def test_live_and_past_cycles_soon_after_a_start_are_not_scored(plant: Database) -> None:
    clock = Clock(LIVE)
    scheduler = Scheduler(plant, clock=clock)
    minutes = (4, 7, 9, 13, SETTLED - 1, SETTLED, SETTLED + 1)
    for minute in minutes:
        clock.now = _at(minute) + timedelta(seconds=30)
        scheduler.tick()
    live = stored_scores(plant)
    assert _reasons(live) == {
        4: None,
        7: "Outside the operating-mode filter: no usable value",  # the step may be a spike
        9: "Outside the operating-mode filter: EQ1.MOTOR > 120",
        13: REASON,  # before that the new level is still taken for a spike
        SETTLED - 1: REASON,
        SETTLED: None,
        SETTLED + 1: None,
    }
    assert [r.di is None for r in live] == [False, *[True] * 4, False, False]
    assert [r.band for r in live[1:5]] == ["Unknown", "Not running", "Unknown", "Unknown"]

    # The re-score starts within the settling time and must still know of the stop.
    version = live[0].version_id
    rescore_period(plant, RescoreRequest(version, _at(13), _at(SETTLED + 1)))
    again = {m: r for m, r in _reasons(stored_scores(plant)).items() if 13 <= m <= SETTLED}
    assert again == {**dict.fromkeys(range(13, SETTLED), REASON), SETTLED: None}


def test_a_period_settles_as_its_cycles_do_one_by_one(plant: Database) -> None:
    _write(plant, _at(30), 60, **{"EQ1.MOTOR": lambda i: 0.0})
    _write(plant, _at(90), 20)
    cycles = [_at(minute) for minute in range(110)]
    with plant.session() as s:
        version = get_model(s, "EQ-1", "main").latest.id
        model = replace(load_version(s, version), startup=StartupBand(60, (), {}))
        found = {c: settling_at(s, [model], c).get(version) for c in cycles}
        assert model.settling(s, cycles) == {c: each for c, each in found.items() if each}
    assert [c for c, each in found.items() if each and each.from_standstill] == cycles[90:99]


def test_training_data_leaves_the_same_cycles_out(plant: Database) -> None:
    with plant.session() as s:
        view = get_model(s, "EQ-1", "main").versions[-1]
        sources = data_sources(s, "EQ-1", view)
        # Two periods, the second beginning just after the start.
        data, _ = sources.gather(s, [Period(_at(0), _at(8)), Period(_at(11), _at(30))])
    kept = [round((t - LIVE) / timedelta(minutes=1)) for t in data.frame.index[data.in_mode]]
    assert kept == [*range(5), *range(SETTLED, 30)]
