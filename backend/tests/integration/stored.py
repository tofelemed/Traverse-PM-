"""What is stored, read the way PMP reads it."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from pmp.core import Actor, Database, series_of
from pmp.ingestion import Quality, read_samples
from pmp.registry import AssetSpec, get_asset, list_tags, upsert_asset
from pmp.scoring.series import score_store
from pmp.scoring.store import ScoreRecord

ACTOR = Actor.system()
FIRST, LAST = datetime(1971, 1, 1, tzinfo=UTC), datetime(2100, 1, 1, tzinfo=UTC)


def stored_samples(db: Database) -> dict[str, list[tuple[datetime, float, Quality]]]:
    """Every tag with samples, by name, oldest sample first."""
    with db.session() as s:
        found = {t.source_name: read_samples(s, t.id, FIRST, LAST) for t in list_tags(s)}
    return {name: rows for name, rows in found.items() if rows}


def forget_samples(db: Database, tag_id: int) -> None:
    with db.session() as s:
        series = series_of(s)
        series.execute(f"delete timeseries {series.database}.sample.t{tag_id}.*")


def quality_and_code(db: Database, tag_id: int) -> tuple[int, int | None]:
    """The quality a tag's one sample is stored with, and the raw code it came from."""
    with db.session() as s:
        series = series_of(s)
        device = f"{series.database}.sample.t{tag_id}"
        columns = series.query(f"select quality, code from {device}").columns
        ((quality, code),) = zip(
            *(columns[f"{device}.{c}"] for c in ("quality", "code")), strict=True
        )
        return quality, code


def stored_scores(db: Database) -> list[ScoreRecord]:
    """Every score with its sensor outputs, oldest first."""
    with db.session() as s:
        series, store = series_of(s), score_store(s)
        names = "status, band, di, health, coverage, envelope, reason"
        found = series.query(f"select {names} from {series.database}.score.*.* align by device")
        rows: list[tuple[Any, ...]] = []
        empty = [None] * len(found.times)  # for a field no device ever had a value for
        devices = found.columns.pop("Device", [])
        for i, device in enumerate(devices):
            model, version = (int(n[1:]) for n in device.split(".")[-2:])
            values = [found.columns.get(n, empty)[i] for n in names.split(", ")]
            rows.append((model, version, series.moment(found.times[i]), *values))
        records = [
            replace(ScoreRecord(*r), outputs=tuple(store.outputs_at(r[1], r[2]))) for r in rows
        ]
    return sorted(records, key=lambda r: (r.ts, r.version_id))


def store_scores(db: Database, records: Iterable[ScoreRecord]) -> None:
    """In place of what the same versions have between their first and last record."""
    versions: dict[tuple[int, int], list[ScoreRecord]] = {}
    for r in records:
        versions.setdefault((r.model_id, r.version_id), []).append(r)
    with db.session() as s:
        for (model, version), rows in versions.items():
            first, last = min(r.ts for r in rows), max(r.ts for r in rows)
            score_store(s).replace(model, version, first, last + timedelta(seconds=1), rows)


def change_scores(db: Database, change: Callable[[ScoreRecord], ScoreRecord]) -> None:
    store_scores(db, [change(r) for r in stored_scores(db)])


def forget_scores(db: Database, model_id: int, version_id: int) -> None:
    with db.session() as s:
        score_store(s).replace(model_id, version_id, FIRST, LAST, [])


def give_type(session: Session, asset_type: str, code: str = "EQ-1") -> None:
    """Makes the equipment one of this type: a failure mode belongs to one."""
    a = get_asset(session, code)
    spec = AssetSpec(code, a.name, a.level, "SITE-A", a.criticality, asset_type)
    upsert_asset(session, ACTOR, spec)
