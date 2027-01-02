"""The forecast an alert gets by itself, so that its time to limit is there when someone
opens it (PHI-001 §12, FR-PRG-02).

An alert is forecast once when it is raised and again every 6 hours while it is open. The
target is the limit still ahead:

- a Warning on the DI: the DI against its alert limit;
- an Alert on the DI: its most important sensor that has an alarm or trip limit on the side
  it is moving to, load-corrected, against that limit;
- a sensor's alert: that sensor against its alarm limit.

Once the value is past the alarm limit, the limit ahead is the trip limit, if the tag has one.

The target is chosen afresh at every repeat, so an alert that grew from a warning moves on
from the DI limit it passed to the plant's own alarm. An alert without such a limit gets no
forecast. An engineer can choose another sensor, window or plant limit; the repeats then keep
those settings. One against a limit of their own is a trial and is not repeated. While the
equipment does not run or is in a planned outage nothing is forecast.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from pmp.alerting import (
    AlertState,
    AlertView,
    RuleKind,
    Severity,
    Source,
    held_alerts,
    list_alerts,
)
from pmp.core import Actor, Database
from pmp.prognostics.domain import ForecastError, UrgencyBands
from pmp.prognostics.service import (
    PLANT_LIMITS,
    REPEAT_EVERY,
    ForecastRequest,
    ForecastView,
    Reference,
    ReferenceBasis,
    Target,
    latest_for_alerts,
    plant_limits,
    resting_models,
    run_forecast,
    stored_for_alerts,
)
from pmp.registry import get_tags

logger = logging.getLogger(__name__)

LOOK_EVERY_S = 60.0


def _sensor_request(
    session: Session, alert: AlertView, moved: Iterable[tuple[int, float]]
) -> ForecastRequest | None:
    """The first of these sensors (tag, z) with a plant limit on the side it moves to."""
    candidates = list(moved)
    tags = {t.id: t for t in get_tags(session, [tag_id for tag_id, _ in candidates])}
    for tag_id, z in candidates:
        tag = tags.get(tag_id)
        if tag is None or not z:
            continue
        direction = 1 if z > 0 else -1
        kind = next(
            (k for k in PLANT_LIMITS if plant_limits(tag, k)[direction] is not None),
            None,
        )
        if kind is None:
            continue
        return ForecastRequest(
            alert.model_id,
            Target.CORRECTED,
            tag_id=tag_id,
            threshold_kind=kind,
            direction=direction,
            alert_id=alert.id,
            then_trip=True,
        )
    return None


def request_for(session: Session, alert: AlertView) -> ForecastRequest | None:
    """What to forecast for an alert nobody chose a target for; None: no limit is ahead."""
    if alert.kind is RuleKind.DI and alert.severity is Severity.WARNING:
        return ForecastRequest(alert.model_id, alert_id=alert.id)
    inputs = alert.trace.get("inputs") or {}
    ids = {name: i.get("tag_id") for name, i in inputs.items()}
    moved = [
        (ids[c["tag"]], float(c["z"]))
        for c in alert.trace.get("contributions") or []
        if ids.get(c.get("tag")) is not None and c.get("z") is not None
    ]
    if alert.kind is RuleKind.SENSOR:
        moved = [(tag_id, z) for tag_id, z in moved if tag_id == alert.tag_id]
        zoned = any(c.source is Source.ZONE for c in alert.conditions)
        if alert.tag_id is not None and zoned:  # raised for its magnitude: upwards
            moved = [(alert.tag_id, 1.0)]
    return _sensor_request(session, alert, moved)


def repeat_of(last: ForecastView) -> ForecastRequest:
    """A person's forecast on newer data, so that an engineer's choice of target stays."""
    return ForecastRequest(
        last.model_id,
        last.target,
        tag_id=last.tag_id,
        threshold_kind=last.threshold_kind,
        direction=None if last.target is Target.DI else last.direction,
        window_days=last.window_days,
        alert_id=last.alert_id,
        reference=Reference.P90
        if last.reference_basis is ReferenceBasis.ESTIMATE_P90
        else Reference.MEDIAN,
        then_trip=True,
    )


def forecast_alerts(
    database: Database,
    now: datetime,
    bands: UrgencyBands | None = None,
    tried: Mapping[int, datetime] | None = None,
) -> dict[int, bool]:
    """Forecast every open alert that is due; alert -> whether a forecast was stored. `tried`
    holds when each alert was last attempted: one that cannot be forecast yet (too little
    data) is not tried again every minute."""
    tried = tried or {}
    with database.session() as session:
        alerts = [
            a
            for a in list_alerts(session)
            if a.state is not AlertState.OUT_OF_SERVICE
            and (a.id not in tried or now - tried[a.id] >= REPEAT_EVERY)
        ]
        held = held_alerts(session, alerts, now)
        resting = resting_models(session)
        alerts = [a for a in alerts if a.id not in held and a.model_id not in resting]
        stored = stored_for_alerts(session, [a.id for a in alerts])
        counting = latest_for_alerts(session, stored)
    out: dict[int, bool] = {}
    for alert in alerts:
        last = stored.get(alert.id)
        if last is not None and alert.id in counting and now - last.created_at < REPEAT_EVERY:
            continue
        out[alert.id] = False
        try:
            with database.session() as session:
                chosen = last is not None and last.created_by is not None
                request = repeat_of(last) if chosen and last else request_for(session, alert)
                if request is not None:
                    run_forecast(
                        session,
                        Actor.system(),
                        request,
                        bands,
                        chosen_by=last.created_by if last else None,
                    )
                    out[alert.id] = True
        except ForecastError as error:
            logger.info("No forecast for alert %s: %s", alert.id, error)
        except Exception:
            logger.exception("The forecast for alert %s failed", alert.id)
    return out


def keep_alert_forecasts(
    database: Database, stop: threading.Event, bands: UrgencyBands | None = None
) -> None:
    """The worker's loop: look for due alerts once a minute until stopped."""
    tried: dict[int, datetime] = {}
    while not stop.wait(LOOK_EVERY_S):
        now = datetime.now(UTC)
        try:
            done = forecast_alerts(database, now, bands, tried)
        except Exception:
            logger.exception("Looking for alerts to forecast failed; trying again")
            continue
        tried = {i: t for i, t in tried.items() if now - t < REPEAT_EVERY}
        tried.update(dict.fromkeys(done, now))
