"""Alert quality of a part of the plant (ISA-18.2 monitoring): which rules deserve a look at
their limits, with the equipment each belongs to."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from pmp.alerting import (
    AlertSource,
    FrequentSource,
    ReturningSource,
    StandingAlert,
    frequent_sources,
    returning_sources,
    standing_alerts,
)
from pmp.modelling import list_active_versions, model_assets
from pmp.registry import get_tags, list_subtree, outage_plan
from pmp.reporting.indicators import Visible


@dataclass(frozen=True)
class Sourced[S: AlertSource]:
    """A source of alerts, with what a reader knows it by."""

    source: S
    asset_id: int
    asset_code: str
    asset_name: str
    model: str
    version: int | None  # in service; None: the model is retired
    sensor: str | None  # None: the Deviation Index


@dataclass(frozen=True)
class AlertQuality:
    alerts: int  # raised in the window
    frequent: list[Sourced[FrequentSource]]
    returning: list[Sourced[ReturningSource]]
    standing: list[Sourced[StandingAlert]]


def alert_quality(
    session: Session,
    start: datetime,
    end: datetime,
    visible: Visible,
    now: datetime | None = None,
) -> AlertQuality:
    """Alerts that a planned outage holds are not standing: they are suppressed by design."""
    now = now or datetime.now(UTC)
    assets = {a.id: a for a in list_subtree(session) if visible(a.path)}
    models = {m: on for m, on in model_assets(session).items() if on[0] in assets}
    in_outage = outage_plan(session, now).covered(now)
    frequent = frequent_sources(session, models, start, end)
    returning = returning_sources(session, models, start, end)
    standing = standing_alerts(
        session, [m for m, (asset_id, _) in models.items() if asset_id not in in_outage], now
    )
    every: list[AlertSource] = [*frequent, *returning, *standing]
    tags = {t.id: t.source_name for t in get_tags(session, {s.tag_id for s in every if s.tag_id})}
    versions = {v.model_id: v.version for v in list_active_versions(session)}

    def sourced[S: AlertSource](found: Iterable[S]) -> list[Sourced[S]]:
        out = []
        for s in found:
            asset_id, model = models[s.model_id]
            asset = assets[asset_id]
            out.append(
                Sourced(
                    source=s,
                    asset_id=asset_id,
                    asset_code=asset.code,
                    asset_name=asset.name,
                    model=model,
                    version=versions.get(s.model_id),
                    sensor=tags.get(s.tag_id) if s.tag_id else None,
                )
            )
        return out

    return AlertQuality(
        alerts=sum(s.count for s in frequent),
        frequent=sourced(frequent),
        returning=sourced(returning),
        standing=sourced(standing),
    )
