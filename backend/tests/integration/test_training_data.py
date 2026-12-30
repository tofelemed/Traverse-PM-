"""The clean-up leaves what the models in service were trained on."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

from pmp.core import Database, apply_retention
from pmp.modelling import Action, change_status, training_data_in_service
from pmp.registry import TagSpec, upsert_tag
from pmp.retained import retention_plan
from tests.integration.stored import stored_samples
from tests.integration.test_scoring_cycle import (  # noqa: F401  (deployed is a fixture)
    ACTOR,
    LIVE,
    T0,
    TAGS,
    _write,
    deployed,
)

pytestmark = pytest.mark.integration
LATER = T0 + timedelta(days=3 * 365)
WARM_UP = timedelta(days=1)


@pytest.fixture
def plant(deployed: Database) -> Iterator[Database]:  # noqa: F811
    """EQ-1's model (trained on T0 to LIVE), a tag only its filter names, and a spare."""
    with deployed.session() as s:
        for name in ("EQ1.SPEED", "EQ1.SPARE"):
            upsert_tag(s, ACTOR, TagSpec("gw-1", name, "EQ-1", "count", 0.0, 400.0, 60))
        s.execute(
            text(
                "INSERT INTO mode_filter (version_id, position, expression) "
                "SELECT id, 9, 'EQ1.SPEED > 1' FROM model_version"
            )
        )
    with pytest.MonkeyPatch.context() as m:
        m.setattr("tests.integration.test_scoring_cycle.TAGS", ("EQ1.SPEED", "EQ1.SPARE"))
        _write(deployed, T0, 4 * 1440 + 60)
    yield deployed
    with deployed.session() as s:  # this run lies in the future: no other is due before it
        s.execute(text("DELETE FROM retention_policy"))


def _clean_up(db: Database, tmp_path: Path) -> dict[str, tuple[datetime, datetime]]:
    """What is left per tag: its first and last sample."""
    plan = retention_plan(tmp_path)
    with db.session() as s:
        apply_retention(s, LATER, 24, plan.tables, kept=plan.kept(s))
    return {name: (rows[0][0], rows[-1][0]) for name, rows in stored_samples(db).items()}


def test_training_data_stays_while_its_model_is_in_service(plant: Database, tmp_path: Path) -> None:
    with plant.session() as s:
        data = training_data_in_service(s)
    # Training and validation follow each other: one period per tag.
    assert {(d.start, d.end) for d in data} == {(T0 - WARM_UP, LIVE)}
    assert len(data) == len(TAGS) + 1

    in_use = {name: (T0, LIVE - timedelta(minutes=1)) for name in (*TAGS, "EQ1.SPEED")}
    assert _clean_up(plant, tmp_path) == in_use  # the spare is gone, and what came after

    with plant.session() as s:
        change_status(s, ACTOR, "EQ-1", "main", Action.PAUSE)
    assert _clean_up(plant, tmp_path) == in_use

    with plant.session() as s:
        change_status(s, ACTOR, "EQ-1", "main", Action.RETIRE)
        assert training_data_in_service(s) == []
    assert _clean_up(plant, tmp_path) == {}
