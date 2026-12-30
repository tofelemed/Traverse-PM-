"""Import from a connected system end to end, with the test database as the plant's SQL
history (gateway ICD §4.1)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text

from pmp.core import Settings
from pmp.ingestion import (
    HistoryError,
    HistoryRequest,
    count_samples,
    make_history_handler,
    run_history_import,
)
from tests.integration.test_ingest_api import SOURCE, setup  # noqa: F401  (fixture)

pytestmark = pytest.mark.integration
T0 = datetime(2026, 9, 1, tzinfo=UTC)
FILE = f'''
[archive]
kind = "sql"
source = "{SOURCE}"
url_env = "HISTORY_URL"
page_size = 7
tag_pattern = "old:{{tag}}"
query = """SELECT ts, value, quality FROM plant_history
           WHERE tag = :tag AND ts >= :start AND ts < :end ORDER BY ts"""
find_query = "SELECT DISTINCT tag FROM plant_history WHERE tag LIKE :pattern ORDER BY tag"
[archive.tags]
"K101.ZI1015.PV" = "POSITION"
[away]
kind = "sql"
source = "{SOURCE}"
url_env = "HISTORY_AWAY"
query = "SELECT :tag, :start, :end"
'''


@pytest.fixture
def plant(
    setup: dict[str, Any],  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[dict[str, Any]]:
    monkeypatch.setenv("HISTORY_URL", setup["url"])
    monkeypatch.setenv("HISTORY_AWAY", "postgresql+psycopg://a:b@127.0.0.1:1/none")
    path = tmp_path / "history.toml"
    path.write_text(FILE)
    with setup["db"].session() as s:
        s.execute(
            text(
                "CREATE TABLE plant_history (tag text, ts timestamptz, value float8, quality text)"
            )
        )
        for i in range(20):
            s.execute(
                text("INSERT INTO plant_history VALUES ('old:K101.TI1012.PV', :ts, :v, :q)"),
                {
                    "ts": T0 + timedelta(seconds=30 * i),
                    "v": None if i == 3 else float(i),
                    "q": "BAD" if i == 4 else "good",
                },
            )
    yield {**setup, "file": path}
    with setup["db"].session() as s:
        s.execute(text("DROP TABLE plant_history"))


def _request(**changes: Any) -> HistoryRequest:
    values = {"connection": "archive", "start": T0, "end": T0 + timedelta(seconds=570)}
    return HistoryRequest(**{**values, **changes})


def _count(plant: dict[str, Any]) -> int:
    with plant["db"].session() as s:
        return count_samples(s)


def test_history_is_read_checked_and_loaded_once(plant: dict[str, Any]) -> None:
    preview = run_history_import(plant["db"], plant["file"], _request(), preview=True)
    assert preview.readings == 18
    assert _count(plant) == 0
    percents: list[float] = []
    report = run_history_import(plant["db"], plant["file"], _request(), on_progress=percents.append)
    assert (report.tags, report.readings, report.without_value) == (2, 18, 1)
    assert report.empty_tags == ["K101.ZI1015.PV"]
    assert report.load is not None
    assert report.load.reconciles
    assert (report.load.loaded, _count(plant)) == (18, 18)
    assert percents == sorted(percents)
    assert percents[-1] == 100
    again = run_history_import(plant["db"], plant["file"], _request())
    assert again.load is not None
    assert (again.load.loaded, _count(plant)) == (0, 18)


def test_averages_are_stored_at_the_start_of_the_interval(plant: dict[str, Any]) -> None:
    begin = T0 + timedelta(seconds=20)  # intervals fall on whole minutes all the same
    run_history_import(
        plant["db"], plant["file"], _request(start=begin, every=timedelta(minutes=1))
    )
    with plant["db"].session() as s:
        rows = s.execute(text("SELECT ts, value FROM sample ORDER BY ts LIMIT 3")).all()
    assert [(ts, value) for ts, value in rows] == [
        (T0, 0.5),
        (T0 + timedelta(minutes=1), 2.0),  # the missing value is left out
        (T0 + timedelta(minutes=2), 5.0),  # and so is the Bad one
    ]


def test_the_job_answers_with_a_problem_or_is_tried_again(plant: dict[str, Any]) -> None:
    handle = make_history_handler(plant["db"], plant["file"])
    assert handle(_request().to_payload())["loaded"] == 18
    assert "NOPE" in handle(_request(tags=("NOPE",)).to_payload())["error"]
    assert "archive, away" in handle(_request(connection="x").to_payload())["error"]
    with pytest.raises(HistoryError, match="cannot be read"):  # the worker tries again
        handle(_request(connection="away").to_payload())


def test_settings_take_the_connection_file(plant: dict[str, Any]) -> None:
    settings = Settings(
        database_url=plant["url"], secret_key="t", history_file=plant["file"], _env_file=None
    )
    assert settings.history_file == plant["file"]
