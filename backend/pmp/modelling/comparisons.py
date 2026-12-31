"""Stored results of comparing algorithms (`pmp compare`), read on a model's page."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from pmp.modelling.models import ModelComparison


@dataclass(frozen=True)
class SavedComparison:
    id: int
    created_at: datetime
    start: datetime
    end: datetime
    models: int
    result: Mapping[str, Any]  # as pmp.comparison.as_record writes it


def save_comparison(
    session: Session,
    model_ids: Sequence[int],
    start: datetime,
    end: datetime,
    result: Mapping[str, Any],
) -> int:
    row = ModelComparison(
        model_ids=list(model_ids), period_start=start, period_end=end, result=dict(result)
    )
    session.add(row)
    session.flush()
    return row.id


def list_comparisons(session: Session, model_id: int, limit: int = 20) -> list[SavedComparison]:
    """The comparisons the model took part in, newest first."""
    rows = session.scalars(
        select(ModelComparison)
        .where(ModelComparison.model_ids.contains([model_id]))
        .order_by(ModelComparison.created_at.desc(), ModelComparison.id.desc())
        .limit(limit)
    )
    return [
        SavedComparison(
            r.id, r.created_at, r.period_start, r.period_end, len(r.model_ids), r.result
        )
        for r in rows
    ]
