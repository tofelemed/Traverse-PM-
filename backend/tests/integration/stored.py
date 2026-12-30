"""What is stored, read the way PMP reads it, whichever store the samples are in."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import text

from pmp.core import Database, series_of
from pmp.ingestion import Quality, read_samples
from pmp.registry import list_tags

FIRST, LAST = datetime(1971, 1, 1, tzinfo=UTC), datetime(2100, 1, 1, tzinfo=UTC)


def stored_samples(db: Database) -> dict[str, list[tuple[datetime, float, Quality]]]:
    """Every tag with samples, by name, oldest sample first."""
    with db.session() as s:
        found = {t.source_name: read_samples(s, t.id, FIRST, LAST) for t in list_tags(s)}
    return {name: rows for name, rows in found.items() if rows}


def forget_samples(db: Database, tag_id: int) -> None:
    with db.session() as s:
        s.execute(text("DELETE FROM sample WHERE tag_id = :t"), {"t": tag_id})
        series = series_of(s)
        if series is not None:
            series.execute(f"delete timeseries {series.database}.sample.t{tag_id}.*")


def quality_and_code(db: Database, tag_id: int) -> tuple[int, int | None]:
    """The quality a tag's one sample is stored with, and the raw code it came from."""
    with db.session() as s:
        series = series_of(s)
        if series is None:
            query = text("SELECT quality, quality_code FROM sample WHERE tag_id = :t")
            quality, code = s.execute(query, {"t": tag_id}).one()
            return quality, code
        device = f"{series.database}.sample.t{tag_id}"
        columns = series.query(f"select quality, code from {device}").columns
        ((quality, code),) = zip(
            *(columns[f"{device}.{c}"] for c in ("quality", "code")), strict=True
        )
        return quality, code
