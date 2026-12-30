"""The samples the models in service were trained and validated on.

They are what a model's result can be reproduced, questioned and compared with, so the
clean-up leaves them however old they are, until the version goes out of service.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from pmp.modelling.definitions import VersionStatus
from pmp.modelling.expressions import parse_expression
from pmp.modelling.models import ModeFilter, Model, ModelSensor, ModelVersion, TrainingPeriod
from pmp.modelling.service import TRAINING, VALIDATION
from pmp.registry import get_asset_by_id, list_tags

_IN_SERVICE = (VersionStatus.DEPLOYED.value, VersionStatus.PAUSED.value)
# The first cycles of a period use the last samples before it.
_BEFORE = timedelta(days=1)


@dataclass(frozen=True)
class TrainingData:
    tag_id: int
    start: datetime
    end: datetime


def _merged(periods: Iterable[tuple[datetime, datetime]]) -> list[tuple[datetime, datetime]]:
    out: list[tuple[datetime, datetime]] = []
    for start, end in sorted(periods):
        if out and start <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], end))
        else:
            out.append((start, end))
    return out


def training_data_in_service(session: Session) -> list[TrainingData]:
    """Per sensor of a Deployed or Paused version, and per tag its operating-mode filters
    name, the periods it needs, oldest first and without overlaps."""
    versions = session.execute(
        select(ModelVersion.id, Model.asset_id)
        .join(Model, Model.id == ModelVersion.model_id)
        .where(ModelVersion.status.in_(_IN_SERVICE))
    ).all()
    periods: dict[int, list[tuple[datetime, datetime]]] = defaultdict(list)
    for version_id, asset_id in versions:
        tags = set(
            session.scalars(select(ModelSensor.tag_id).where(ModelSensor.version_id == version_id))
        )
        filters = session.scalars(
            select(ModeFilter.expression).where(ModeFilter.version_id == version_id)
        ).all()
        if filters:
            names = set().union(*(parse_expression(f).names for f in filters))
            asset = get_asset_by_id(session, asset_id)
            tags |= {t.id for t in list_tags(session, asset.code) if t.source_name in names}
        used = [
            (p.starts_at - _BEFORE, p.ends_at)
            for p in session.scalars(
                select(TrainingPeriod).where(
                    TrainingPeriod.version_id == version_id,
                    TrainingPeriod.kind.in_((TRAINING, VALIDATION)),
                )
            )
        ]
        for tag_id in tags:
            periods[tag_id] += used
    return [
        TrainingData(tag_id, start, end)
        for tag_id, spans in sorted(periods.items())
        for start, end in _merged(spans)
    ]
