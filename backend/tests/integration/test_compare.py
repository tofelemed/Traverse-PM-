"""`pmp compare` on a simulated pump: every algorithm on the same stored data."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from pmp.comparison import as_record, compare, scored_period
from pmp.core import Actor, Database
from pmp.demo import (
    FLEET,
    draft_machine_models,
    load_machines,
    register_machines,
    write_events,
)
from pmp.diagnostics import import_library
from pmp.evaluation import read_events
from pmp.library_backtest import backtest_library
from pmp.modelling import (
    Candidate,
    ModelError,
    get_model,
    list_comparisons,
    list_models,
    save_comparison,
)
from pmp.registry import sync_library

pytestmark = pytest.mark.integration

END = datetime(2026, 9, 1, tzinfo=UTC)
DAYS = 45
LIBRARY = Path(__file__).parents[3] / "data" / "demo" / "library.json"


def test_candidates_are_compared_and_nothing_is_stored(
    clean_ingestion: Database, tmp_path: Path
) -> None:
    db = clean_ingestion
    pump = next(m for m in FLEET if m.code == "P-14")  # misalignment
    with db.session() as s:
        sync_library(s)
    with db.session() as s:
        register_machines(s, Actor.system(), [pump])
    loaded = load_machines(db, [pump], END, DAYS, seed=1)
    with db.session() as s:
        draft_machine_models(s, Actor.system(), [pump], END, DAYS)
    write_events(loaded.events, tmp_path / "events.csv")
    events = read_events(tmp_path / "events.csv", END)

    candidates = [Candidate("aakr"), Candidate("pca", {"variance": 0.99}), Candidate("boosted")]
    models = [(pump.asset, "main")]
    result = compare(db, models, candidates, events, END)

    assert [f.description for f in result.faults] == [loaded.events[0].description]
    for r in result.results:
        assert r.with_sensor_rules.found == 1, r.candidate.label
        assert 0 <= r.trials[0].following <= 1
        assert r.trials[0].times[0] >= result.results[0].trials[0].times[0]
    boosted = result.results[2].trials[0]
    assert boosted.following == 0  # a virtual sensor never sees its own value

    period = scored_period(result)
    assert period
    assert loaded.events[0].start < period[1] <= END
    with db.session() as s:
        (model_id,) = [m.id for m in list_models(s)]
        assert list_comparisons(s, model_id) == []
        save_comparison(s, [model_id], *period, as_record(result))
    with db.session() as s:
        (saved,) = list_comparisons(s, model_id)
        assert list_comparisons(s, model_id + 1) == []
    assert (saved.models, saved.start, saved.end) == (1, *period)
    assert [c["label"] for c in saved.result["candidates"]] == [
        r.candidate.label for r in result.results
    ]
    assert saved.result["candidates"][0]["with_sensor_rules"]["found"] == 1

    # the library names the fault, and reports a mode it does not hold
    library = json.loads(LIBRARY.read_text(encoding="utf-8"))
    with db.session() as s:
        import_library(s, Actor.system(), library, "test")
    tested = backtest_library(db, models, Candidate("aakr"), events, END)
    assert [r.event.failure_mode for r in tested.results] == ["misalignment"]
    assert tested.results[0].cycles > 100
    assert tested.results[0].among_two > 0.8
    other = [replace(events[0], failure_mode="no_such_mode")]
    assert backtest_library(db, models, Candidate("aakr"), other, END).unknown == tuple(other)

    with db.session() as s:
        versions = get_model(s, pump.asset, "main").versions
    assert [v.status.value for v in versions] == ["Draft"]
    with pytest.raises(ModelError, match="nothing to score"):
        compare(db, models, candidates, events, loaded.events[0].start.replace(year=2025))
