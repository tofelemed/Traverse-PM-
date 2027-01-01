"""Subscriptions, matching, throttling and delivery (UC-15, FR-NOT-01, UCS §6.10).

The notifier follows two logs with cursors: the alert event log (raise, escalate) and the
case activity log (assignment, closure as a false alert), and checks overdue cases once a
day. Each event is matched to the subscriptions of the users who may see its asset; the
throttling rules then decide, per user, to send it, skip it (the alert was notified within
30 minutes) or hold it for an hourly summary (20 an hour). Shelved alerts, alerts of
models out of service and re-scored history are not notified. Each notification is a row
of the delivery log, sent by the worker with retries for up to an hour.
"""

from __future__ import annotations

import logging
import smtplib
import ssl
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from email.message import EmailMessage
from typing import Protocol

from sqlalchemy import ColumnElement, Select, and_, func, or_, select, true
from sqlalchemy.orm import Session

from pmp.alerting import (
    AlertState,
    AlertView,
    Severity,
    alert_events_since,
    get_alerts,
    last_alert_event_id,
)
from pmp.cases import (
    ActivityType,
    CaseError,
    case_events_since,
    get_case,
    last_case_event_id,
    overdue_cases,
)
from pmp.core import (
    Actor,
    Database,
    Permission,
    Person,
    Settings,
    active_people,
    audit_change,
    authorize,
    configure_default_zone,
    plant_day,
    plant_time_zone,
    plant_zone,
)
from pmp.ingestion import MAX_SKEW_S, refusal_text, source_health
from pmp.modelling import ModelError, get_model_by_id, model_asset_code, model_assets
from pmp.notifications.domain import (
    DIGEST_HOUR,
    HISTORY_LAG,
    PER_ALERT,
    PER_HOUR,
    Decision,
    EventKind,
    NotificationError,
    Status,
    SubscriptionSpec,
    contributors_text,
    decide,
    in_quiet_hours,
    is_history,
    matches,
    next_attempt,
    summary_text,
)
from pmp.notifications.models import (
    CursorRow,
    NotificationPrefRow,
    NotificationRow,
    SubscriptionRow,
)
from pmp.registry import (
    AssetView,
    RegistryError,
    find_asset,
    get_asset_by_id,
    get_tags,
    outage_plan,
    sources_in_outage,
)
from pmp.scoring import cycle_outputs, get_runtime_statuses

logger = logging.getLogger(__name__)
ALERT_ACTIONS = {"raise": EventKind.ALERT_RAISED, "escalate": EventKind.ALERT_ESCALATED}
SILENT_STATES = {AlertState.SHELVED, AlertState.OUT_OF_SERVICE}
BATCH = 100
FAILURES_A_PASS = 3  # so many in a row: the relay is away


# ------------------------------------------------------------------ subscriptions


@dataclass(frozen=True)
class SubscriptionView:
    id: int
    user_id: int
    scope_asset_id: int | None
    scope_code: str | None
    min_priority: str
    events: tuple[EventKind, ...]
    channel: str
    enabled: bool
    created_at: datetime
    updated_at: datetime
    delivery: str = "immediate"

    @property
    def spec(self) -> SubscriptionSpec:
        return SubscriptionSpec(
            self.min_priority, self.events, self.scope_asset_id, self.enabled, self.delivery
        )


def _sub_view(session: Session, row: SubscriptionRow) -> SubscriptionView:
    scope = get_asset_by_id(session, row.scope_asset_id).code if row.scope_asset_id else None
    return SubscriptionView(
        row.id,
        row.user_id,
        row.scope_asset_id,
        scope,
        row.min_priority,
        tuple(EventKind(e) for e in row.events if e in EventKind._value2member_map_),
        row.channel,
        row.enabled,
        row.created_at,
        row.updated_at,
        row.delivery,
    )


def _own(actor: Actor) -> int:
    authorize(actor, Permission.OWN_SUBSCRIPTIONS, what="notification subscriptions", anywhere=True)
    if actor.user_id is None:
        raise NotificationError("Subscriptions belong to a user")
    return actor.user_id


def list_subscriptions(session: Session, actor: Actor) -> list[SubscriptionView]:
    user_id = _own(actor)
    rows = session.scalars(
        select(SubscriptionRow)
        .where(SubscriptionRow.user_id == user_id)
        .order_by(SubscriptionRow.id)
    ).all()
    return [_sub_view(session, r) for r in rows]


def save_subscription(
    session: Session,
    actor: Actor,
    spec: SubscriptionSpec,
    subscription_id: int | None = None,
    now: datetime | None = None,
) -> SubscriptionView:
    """Create, or change, one of the actor's own subscriptions (ARC §9.2: every role)."""
    user_id = _own(actor)
    spec.check()
    if spec.scope_asset_id is not None:
        try:
            path = get_asset_by_id(session, spec.scope_asset_id).path
        except RegistryError:
            path = None
        # The same answer for equipment outside the user's part of the plant (ASVS 4.2.1).
        principal = actor.principal
        if path is None or (principal is not None and not principal.grant(Permission.VIEW, path)):
            raise NotificationError(f"Asset {spec.scope_asset_id} does not exist")
    content = {
        "scope_asset_id": spec.scope_asset_id,
        "min_priority": spec.min_priority,
        "events": [e.value for e in spec.events],
        "enabled": spec.enabled,
        "delivery": spec.delivery,
    }
    same = select(SubscriptionRow).where(
        SubscriptionRow.user_id == user_id,
        SubscriptionRow.scope_asset_id.is_not_distinct_from(spec.scope_asset_id),
        SubscriptionRow.min_priority == spec.min_priority,
        SubscriptionRow.delivery == spec.delivery,
    )
    twins = [r.id for r in session.scalars(same) if set(r.events) == set(spec.events)]
    if twins and subscription_id not in twins:
        raise NotificationError("You already have this subscription")
    if subscription_id is None:
        row = SubscriptionRow(user_id=user_id, channel="email", **content)
        session.add(row)
        before = None
    else:
        found = session.get(SubscriptionRow, subscription_id)
        if found is None or found.user_id != user_id:
            raise NotificationError(f"Subscription {subscription_id} does not exist")
        row = found
        before = {
            "scope_asset_id": row.scope_asset_id,
            "min_priority": row.min_priority,
            "events": list(row.events),
            "enabled": row.enabled,
            "delivery": row.delivery,
        }
        for key, value in content.items():
            setattr(row, key, value)
        if now is not None:
            row.updated_at = now
    session.flush()
    session.refresh(row)
    audit_change(
        session,
        actor,
        entity="subscription",
        entity_id=row.id,
        action="create" if before is None else "update",
        before=before,
        after=content,
    )
    return _sub_view(session, row)


def delete_subscription(session: Session, actor: Actor, subscription_id: int) -> None:
    user_id = _own(actor)
    row = session.get(SubscriptionRow, subscription_id)
    if row is None or row.user_id != user_id:
        raise NotificationError(f"Subscription {subscription_id} does not exist")
    session.delete(row)
    audit_change(session, actor, entity="subscription", entity_id=subscription_id, action="delete")


# ------------------------------------------------------------------ delivery log


@dataclass(frozen=True)
class NotificationView:
    id: int
    user_id: int
    event: EventKind
    alert_id: int | None
    case_id: int | None
    recipient: str
    subject: str
    body: str
    status: Status
    attempts: int
    next_attempt_at: datetime | None
    last_error: str | None
    summary_id: int | None
    created_at: datetime
    sent_at: datetime | None


def _note_view(r: NotificationRow) -> NotificationView:
    return NotificationView(
        r.id, r.user_id, EventKind(r.event), r.alert_id, r.case_id, r.recipient, r.subject,
        r.body, Status(r.status), r.attempts, r.next_attempt_at, r.last_error, r.summary_id,
        r.created_at, r.sent_at,
    )  # fmt: skip


def list_deliveries(
    session: Session,
    actor: Actor,
    *,
    status: Status | None = None,
    user_id: int | None = None,
    limit: int = 200,
) -> list[NotificationView]:
    """The delivery log, newest first (administrators, plan 8.5)."""
    authorize(actor, Permission.ADMINISTRATION, None, what="the notification log")
    query = select(NotificationRow).order_by(NotificationRow.id.desc()).limit(limit)
    if status is not None:
        query = query.where(NotificationRow.status == status.value)
    if user_id is not None:
        query = query.where(NotificationRow.user_id == user_id)
    return [_note_view(r) for r in session.scalars(query).all()]


# ------------------------------------------------------------------ matching


@dataclass(frozen=True)
class Recipient:
    person: Person
    email: str
    digest: bool = False  # every matching subscription is a daily digest


def _subscriptions(session: Session, user_ids: Iterable[int]) -> dict[int, list[SubscriptionSpec]]:
    out: dict[int, list[SubscriptionSpec]] = {}
    ids = sorted(set(user_ids))
    if not ids:
        return out
    for row in session.scalars(
        select(SubscriptionRow).where(
            SubscriptionRow.user_id.in_(ids), SubscriptionRow.enabled.is_(True)
        )
    ).all():
        events = tuple(EventKind(e) for e in row.events if e in EventKind._value2member_map_)
        out.setdefault(row.user_id, []).append(
            SubscriptionSpec(
                row.min_priority, events, row.scope_asset_id, row.enabled, row.delivery
            )
        )
    return out


NEEDS = {
    EventKind.MODEL_REVIEW: Permission.MODELS,
    EventKind.SOURCE_STALE: Permission.ADMINISTRATION,
}


def recipients(
    session: Session,
    event: EventKind,
    priority: str | None,
    asset_path: str | None,
    only: Iterable[int] | None = None,
) -> list[Recipient]:
    """Active users with an e-mail address whose subscription matches the event and who
    may see the asset (and, for some events, act on it)."""
    people = [p for p in active_people(session, only) if p.email]
    subs = _subscriptions(session, [p.principal.user_id for p in people])
    found = []
    for person in people:
        if not person.principal.grant(Permission.VIEW, asset_path):
            continue
        needed = NEEDS.get(event)
        if needed is not None and not person.principal.grant(needed, asset_path):
            continue
        hits = [
            s
            for s in subs.get(person.principal.user_id, [])
            if matches(s, event, priority, asset_path)
        ]
        if hits:
            digest = all(s.delivery == "daily" for s in hits)
            found.append(Recipient(person, person.email or "", digest))
    return found


def _last_for_alert(session: Session, user_id: int, alert_id: int) -> datetime | None:
    found: datetime | None = session.scalar(
        select(func.max(NotificationRow.created_at)).where(
            NotificationRow.user_id == user_id, NotificationRow.alert_id == alert_id
        )
    )
    return found


def _recent_count(session: Session, user_id: int, now: datetime) -> int:
    return int(
        session.scalar(
            select(func.count())
            .select_from(NotificationRow)
            .where(
                NotificationRow.user_id == user_id,
                NotificationRow.created_at > now - timedelta(hours=1),
                NotificationRow.status.in_(
                    [Status.PENDING.value, Status.SENT.value, Status.FAILED.value]
                ),
            )
        )
        or 0
    )


def _queue(
    session: Session,
    people: Sequence[Recipient],
    event: EventKind,
    subject: str,
    body: str,
    now: datetime,
    *,
    alert_id: int | None = None,
    case_id: int | None = None,
) -> int:
    queued = 0
    tuning = current_tuning()
    for r in people:
        user_id = r.person.principal.user_id
        last = _last_for_alert(session, user_id, alert_id) if alert_id is not None else None
        decision = decide(now, last, _recent_count(session, user_id, now), tuning.per_alert)
        if decision is Decision.SKIP:
            continue
        if r.digest:
            status = Status.DIGEST
        elif decision is Decision.HOLD or _quiet(session, user_id, now, tuning):
            status = Status.HELD
        else:
            status = Status.PENDING
        session.add(
            NotificationRow(
                user_id=user_id,
                event=event.value,
                alert_id=alert_id,
                case_id=case_id,
                recipient=r.email,
                subject=subject,
                body=body,
                status=status.value,
                attempts=0,
                next_attempt_at=now,
                created_at=now,
            )
        )
        session.flush()
        queued += 1
    return queued


# ------------------------------------------------------------------ content


def _clock(session: Session, at: datetime) -> str:
    """As every screen shows it: "1 Jan 2027 13:05 (Asia/Dubai)"."""
    local = at.astimezone(plant_zone(session))
    return f"{local.day} {local:%b %Y %H:%M} ({plant_time_zone(session)})"


def _path_label(session: Session, asset: AssetView) -> str:
    names = []
    for part in asset.path.split("."):
        if part.isdigit():
            node = get_asset_by_id(session, int(part))
            names.append(node.code if node.id == asset.id else node.name)
    return " / ".join(names) or asset.code


def _alert_content(
    session: Session,
    alert: AlertView,
    event: EventKind,
    event_time: datetime,
    priority: str,
    severity: str,
    asset: AssetView,
    public_url: str,
    late: bool = False,
) -> tuple[str, str]:
    try:
        model = get_model_by_id(session, alert.model_id)
        version = next((v for v in model.versions if v.id == alert.version_id), model.latest)
        model_text = f"{model.asset_code} / {model.name} v{version.version}"
        names = {s.tag_id: s.source_name for s in version.sensors}
    except ModelError:
        model_text, names = f"model {alert.model_id}", {}
    runtime = next((r for r in get_runtime_statuses(session) if r.model_id == alert.model_id), None)
    if alert.tag_id is not None and alert.tag_id not in names:  # a zoned tag beside the model
        names |= {t.id: t.source_name for t in get_tags(session, [alert.tag_id])}
    outputs = sorted(
        (
            o
            for o in cycle_outputs(session, alert.version_id, event_time)
            if o.contribution is not None  # none in a cycle that was not scored
        ),
        key=lambda o: -(o.contribution or 0),
    )[:3]
    what = "DI" if alert.kind.value == "di" else names.get(alert.tag_id or 0, "sensor")
    verb = "escalated to Alert" if event is EventKind.ALERT_ESCALATED else "raised"
    subject = f"[PMP] {priority} {severity} {verb} · {asset.code} · {what}"
    di = "—" if runtime is None or runtime.di is None else f"{runtime.di:.1f} %"
    health = "—" if runtime is None or runtime.health is None else f"{runtime.health:.0f}"
    lines = [
        f"{severity} {verb} on {asset.code} ({what}).",
        *([f"{alert.limit_text}."] if alert.limit_text else []),
        *(["This e-mail is late: notification was interrupted."] if late else []),
        "",
        f"Asset:     {_path_label(session, asset)}",
        f"Model:     {model_text}",
        f"Severity:  {severity}",
        f"Priority:  {priority}",
        f"DI:        {di}",
        f"Health:    {health}",
        "Top contributors: "
        + contributors_text((names.get(o.tag_id, str(o.tag_id)), o.contribution) for o in outputs),
        f"Time:      {_clock(session, event_time)}",
        "",
        f"Open the alert: {public_url.rstrip('/')}/assets/{asset.id}?alert={alert.id}",
    ]
    return subject, "\n".join(lines)


# ------------------------------------------------------------------ collection


def _cursor(session: Session, name: str, initial: int) -> CursorRow:
    row = session.get(CursorRow, name, with_for_update=True)
    if row is None:  # first run: start at the end, so history is never notified
        row = CursorRow(name=name, position=initial)
        session.add(row)
        session.flush()
    return row


def collect_alerts(session: Session, now: datetime, public_url: str) -> int:
    cursor = _cursor(session, "alert_event", last_alert_event_id(session))
    events = alert_events_since(session, cursor.position, ALERT_ACTIONS, BATCH)
    if not events:
        return 0
    alerts = {a.id: a for a in get_alerts(session, sorted({e.alert_id for e in events}))}
    in_outage = outage_plan(session, now).covered(now)
    queued = 0
    for ev in events:
        cursor.position = ev.id
        alert = alerts.get(ev.alert_id)
        if alert is None or alert.state in SILENT_STATES or not ev.priority:
            continue  # shelved or out of service (UCS §6.10 suppression)
        if is_history(ev.ts, ev.recorded_at):
            continue
        late = now - ev.ts > HISTORY_LAG  # the notifier or the worker was away
        if late and alert.closed_at is not None:
            continue
        asset = find_asset(session, model_asset_code(session, alert.model_id))
        if asset is None or asset.id in in_outage:
            continue
        if ev.severity == Severity.WARNING.value:
            continue  # on the watch list: nobody has to respond, so nobody is told (ISA-18.2)
        kind = ALERT_ACTIONS[ev.action]
        people = recipients(session, kind, ev.priority, asset.path)
        if kind is EventKind.ALERT_ESCALATED:  # the first anyone hears of it
            told = {p.person.principal.user_id for p in people}
            people += [
                p
                for p in recipients(session, EventKind.ALERT_RAISED, ev.priority, asset.path)
                if p.person.principal.user_id not in told
            ]
        if not people:
            continue
        subject, body = _alert_content(
            session, alert, kind, ev.ts, ev.priority, ev.severity, asset, public_url, late
        )
        queued += _queue(session, people, kind, subject, body, now, alert_id=alert.id)
    return queued


def collect_cases(
    session: Session, now: datetime, public_url: str, settle: timedelta = timedelta(0)
) -> int:
    cursor = _cursor(session, "case_activity", last_case_event_id(session))
    events = case_events_since(
        session,
        cursor.position,
        [ActivityType.ASSIGNMENT, ActivityType.CLOSURE],
        BATCH,
        settle=settle,
    )
    queued = 0
    for ev in events:
        cursor.position = ev.id
        try:
            c = get_case(session, ev.case_id)
        except CaseError:
            continue
        link = f"{public_url.rstrip('/')}/cases/{c.id}"
        if ev.type is ActivityType.ASSIGNMENT:
            to = ev.data.get("to")
            if not isinstance(to, int) or to == ev.author_id:
                continue  # unassigned, or assigned to themselves
            kind = EventKind.CASE_ASSIGNED
            people = recipients(session, kind, c.priority, c.asset_path, only=[to])
            subject = f"[PMP] {c.number} assigned to you · {c.priority} · {c.asset_code}"
            body = "\n".join(
                [
                    f"{c.number} · {c.title}",
                    "",
                    f"Asset:     {c.asset_code}",
                    f"Priority:  {c.priority}",
                    f"Status:    {c.status.value}",
                    f"Due:       {c.due.isoformat() if c.due else '—'}",
                    "",
                    f"Open the case: {link}",
                ]
            )
        elif ev.data.get("outcome") == "false_alert":
            kind = EventKind.MODEL_REVIEW
            people = recipients(session, kind, c.priority, c.asset_path)
            models = sorted({a["model_id"] for a in c.snapshot.get("alerts", [])})
            subject = f"[PMP] Review {c.asset_code}: {c.number} closed as a false alert"
            body = "\n".join(
                [
                    f"{c.number} · {c.title} was closed as a false alert.",
                    "Please review the model's alert limits or retrain it (UC-13).",
                    "",
                    f"Asset:     {c.asset_code}",
                    "Models:    " + ", ".join(str(m) for m in models),
                    f"Lessons:   {c.lessons or '—'}",
                    "",
                    f"Open the case: {link}",
                ]
            )
        else:
            continue
        queued += _queue(session, people, kind, subject, body, now, case_id=c.id)
    return queued


def collect_overdue(session: Session, now: datetime, public_url: str) -> int:
    """Once a day at the plant: each open case past its due date reminds its assignee."""
    cursor, today = _cursor(session, "overdue", 0), plant_day(session, now)
    if cursor.checked_at is not None and plant_day(session, cursor.checked_at) >= today:
        return 0
    cursor.checked_at = now
    queued = 0
    for c in overdue_cases(session, today):
        if c.assignee_id is None:
            continue
        kind = EventKind.CASE_OVERDUE
        people = recipients(session, kind, c.priority, c.asset_path, only=[c.assignee_id])
        due = c.due.isoformat() if c.due else "—"
        subject = f"[PMP] {c.number} is overdue · {c.priority} · {c.asset_code}"
        body = "\n".join(
            [
                f"{c.number} · {c.title} was due on {due} and is {c.status.value.lower()}.",
                "",
                f"Open the case: {public_url.rstrip('/')}/cases/{c.id}",
            ]
        )
        queued += _queue(session, people, kind, subject, body, now, case_id=c.id)
    return queued


def collect_sources(session: Session, now: datetime, public_url: str) -> int:
    """FR-ING-07: a source that stops sending, or whose samples are all refused, warns
    subscribed administrators once: nothing more until its data has been accepted again and
    stopped again. A source that never sent anything is shown on the screen but not
    e-mailed."""
    queued = 0
    in_outage = sources_in_outage(session, now)
    for source in source_health(session, now, rates=False):
        if source.refused_since is not None:
            since = source.refused_since
            subject = f"[PMP] Data source refused · {source.source}"
            what = (
                f"Every sample of source {source.source} has been refused since "
                f"{since:%Y-%m-%d %H:%M} UTC ({refusal_text(source.refused_reason)})."
            )
        elif (
            source.stale and source.last_received_at is not None and source.source not in in_outage
        ):
            since = source.last_received_at
            subject = f"[PMP] Data source stale · {source.source}"
            what = (
                f"Source {source.source} has sent nothing for "
                f"{int((now - since).total_seconds())} s (scan interval {source.interval_s} s)."
            )
        else:
            continue
        already = session.scalar(
            select(func.count())
            .select_from(NotificationRow)
            .where(
                NotificationRow.event == EventKind.SOURCE_STALE.value,
                NotificationRow.subject == subject,
                NotificationRow.created_at > since,
            )
        )
        if already:
            continue
        people = recipients(session, EventKind.SOURCE_STALE, None, None)
        if not people:
            continue
        skew = (
            f"{source.skew_s:+.0f} s (above {MAX_SKEW_S} s: check the gateway clock)"
            if source.skewed and source.skew_s is not None
            else "within limits"
        )
        body = "\n".join(
            [
                what,
                "Models scoring its sensors will show Insufficient data.",
                "",
                "Last received:  "
                + (_clock(session, source.last_received_at) if source.last_received_at else "—"),
                "Newest sample:  "
                + (_clock(session, source.last_sample_ts) if source.last_sample_ts else "—"),
                *([f"Clock skew:     {skew}"] if source.refused_since is None else []),
                "",
                f"Live data: {public_url.rstrip('/')}/system/ingestion",
            ]
        )
        queued += _queue(session, people, EventKind.SOURCE_STALE, subject, body, now)
    return queued


# ------------------------------------------------------------------ sending


class Sender(Protocol):
    def send(self, to: str, subject: str, body: str) -> None: ...


class SmtpSender:
    """The SMTP relay (ARC §9.1 conduit C3: port 587 with STARTTLS)."""

    def __init__(self, settings: Settings, timeout_s: float = 20.0) -> None:
        if not settings.smtp_host:
            raise NotificationError("No SMTP host is configured (PMP_SMTP_HOST)")
        self.host = settings.smtp_host
        self.port = settings.smtp_port
        self.user = settings.smtp_user
        self.password = (
            settings.smtp_password.get_secret_value() if settings.smtp_password else None
        )
        self.sender = settings.smtp_from
        self.starttls = settings.smtp_starttls
        # The relay's certificate and name are checked; without a context smtplib checks none.
        self.tls = ssl.create_default_context(
            cafile=str(settings.smtp_ca_file) if settings.smtp_ca_file else None
        )
        self.timeout_s = timeout_s

    def send(self, to: str, subject: str, body: str) -> None:
        message = EmailMessage()
        message["From"] = self.sender
        message["To"] = to
        message["Subject"] = subject
        message.set_content(body)
        with smtplib.SMTP(self.host, self.port, timeout=self.timeout_s) as smtp:
            if self.starttls:
                smtp.starttls(context=self.tls)
            if self.user and self.password:
                smtp.login(self.user, self.password)
            smtp.send_message(message)


def summarise(session: Session, now: datetime, public_url: str) -> int:
    """Users over the hourly cap get one summary of what was held, once below it again."""
    may_go = _may_go(session, now)
    users = session.scalars(
        select(NotificationRow.user_id)
        .where(NotificationRow.status == Status.HELD.value, may_go)
        .distinct()
    ).all()
    made = 0
    tuning = current_tuning()
    for user_id in users:
        if _recent_count(session, user_id, now) >= PER_HOUR or _quiet(
            session, user_id, now, tuning
        ):
            continue
        held = session.scalars(
            select(NotificationRow)
            .where(
                NotificationRow.user_id == user_id,
                NotificationRow.status == Status.HELD.value,
                may_go,
            )
            .order_by(NotificationRow.id)
            .with_for_update()
        ).all()
        subject, body = summary_text([h.subject for h in held], public_url.rstrip("/") + "/alerts")
        summary = NotificationRow(
            user_id=user_id,
            event=EventKind.SUMMARY.value,
            recipient=held[0].recipient,
            subject=subject,
            body=body,
            status=Status.PENDING.value,
            attempts=0,
            next_attempt_at=now,
            created_at=now,
        )
        session.add(summary)
        session.flush()
        for h in held:
            h.status = Status.SUMMARISED.value
            h.summary_id = summary.id
        made += 1
    return made


def send_digests(session: Session, now: datetime, public_url: str) -> int:
    """Daily-digest notifications collected before today's digest hour (plant time) go out
    as one summary per user."""
    local = now.astimezone(plant_zone(session))
    cut = local.replace(hour=DIGEST_HOUR, minute=0, second=0, microsecond=0)
    if local < cut:
        cut -= timedelta(days=1)
    may_go = _may_go(session, now)
    users = session.scalars(
        select(NotificationRow.user_id)
        .where(
            NotificationRow.status == Status.DIGEST.value, NotificationRow.created_at < cut, may_go
        )
        .distinct()
    ).all()
    made = 0
    for user_id in users:
        rows = session.scalars(
            select(NotificationRow)
            .where(
                NotificationRow.user_id == user_id,
                NotificationRow.status == Status.DIGEST.value,
                NotificationRow.created_at < cut,
                may_go,
            )
            .order_by(NotificationRow.id)
            .with_for_update()
        ).all()
        subject, body = summary_text([r.subject for r in rows], public_url.rstrip("/") + "/alerts")
        digest = NotificationRow(
            user_id=user_id,
            event=EventKind.SUMMARY.value,
            recipient=rows[0].recipient,
            subject=f"Daily digest: {subject}",
            body=body,
            status=Status.PENDING.value,
            attempts=0,
            next_attempt_at=now,
            created_at=now,
        )
        session.add(digest)
        session.flush()
        for r in rows:
            r.status = Status.SUMMARISED.value
            r.summary_id = digest.id
        made += 1
    return made


@dataclass(frozen=True)
class Tuning:
    """Delivery settings fixed by the administrator for everyone (PMP_NOTIFY_*). Quiet hours
    and the digest follow the plant time zone (pmp.core.plant)."""

    per_alert: timedelta = PER_ALERT


_tuning = Tuning()


def configure_tuning(per_alert_minutes: int, zone: str) -> None:
    """Called once at start-up with the settings; `zone` is the installation's default plant
    time zone, until an administrator chooses one."""
    global _tuning
    _tuning = Tuning(timedelta(minutes=per_alert_minutes))
    configure_default_zone(zone)


def current_tuning() -> Tuning:
    return _tuning


def _quiet(session: Session, user_id: int, now: datetime, tuning: Tuning) -> bool:
    pref = session.get(NotificationPrefRow, user_id)
    if pref is None:
        return False
    hour = now.astimezone(plant_zone(session)).hour
    return in_quiet_hours(hour, pref.quiet_start, pref.quiet_end)


@dataclass(frozen=True)
class Preferences:
    quiet_start: int | None
    quiet_end: int | None
    per_alert_minutes: int
    time_zone: str
    digest_hour: int


def get_preferences(session: Session, actor: Actor) -> Preferences:
    user_id = _own(actor)
    pref = session.get(NotificationPrefRow, user_id)
    tuning = current_tuning()
    return Preferences(
        pref.quiet_start if pref else None,
        pref.quiet_end if pref else None,
        int(tuning.per_alert.total_seconds() // 60),
        plant_time_zone(session),
        DIGEST_HOUR,
    )


def set_quiet_hours(
    session: Session, actor: Actor, start: int | None, end: int | None
) -> Preferences:
    """The actor's own quiet hours; both None: none."""
    user_id = _own(actor)
    if (start is None) != (end is None):
        raise NotificationError("Give both the start and the end of the quiet hours, or neither")
    for hour in (start, end):
        if hour is not None and not 0 <= hour <= 23:
            raise NotificationError("Quiet hours are whole hours from 0 to 23")
    pref = session.get(NotificationPrefRow, user_id)
    if pref is None:
        pref = NotificationPrefRow(user_id=user_id)
        session.add(pref)
    before = {"quiet_start": pref.quiet_start, "quiet_end": pref.quiet_end}
    pref.quiet_start, pref.quiet_end = start, end
    session.flush()
    audit_change(
        session,
        actor,
        entity="notification_preference",
        entity_id=user_id,
        action="update",
        before=before,
        after={"quiet_start": start, "quiet_end": end},
    )
    return get_preferences(session, actor)


WAITING = (Status.PENDING.value, Status.HELD.value, Status.DIGEST.value)


def _may_go(session: Session, now: datetime) -> ColumnElement[bool]:
    """An e-mail about an alert whose equipment went into a planned outage before it was sent
    waits until the outage is over."""
    in_outage = outage_plan(session, now).covered(now)
    if not in_outage:
        return true()
    about = session.scalars(
        select(NotificationRow.alert_id)
        .where(NotificationRow.status.in_(WAITING), NotificationRow.alert_id.is_not(None))
        .distinct()
    ).all()
    assets = model_assets(session)
    found = get_alerts(session, [i for i in about if i is not None])
    held = [a.id for a in found if assets[a.model_id][0] in in_outage]
    return or_(NotificationRow.alert_id.is_(None), NotificationRow.alert_id.not_in(held))


def _due(session: Session, now: datetime) -> Select[int]:
    return select(NotificationRow.id).where(
        NotificationRow.status == Status.PENDING.value,
        NotificationRow.next_attempt_at <= now,
        _may_go(session, now),
    )


def _still_open(session: Session, alert_id: int | None) -> bool:
    return alert_id is not None and any(
        a.closed_at is None for a in get_alerts(session, [alert_id])
    )


def deliver(database: Database, sender: Sender, now: datetime) -> tuple[int, int]:
    """Send what is due, each e-mail in its own transaction, so that what was sent is never
    sent again. A failure is retried with back-off for up to an hour, and for as long as its
    alert is open. After some failures in a row the rest waits for the next pass: the relay is
    away, and each attempt can take as long as its time-out."""
    with database.session() as session:
        due = _due(session, now)
        ids = session.scalars(due.order_by(NotificationRow.id).limit(BATCH)).all()
    sent = failed = in_a_row = 0
    for i in ids:
        with database.session() as session:
            row = session.scalars(
                select(NotificationRow)
                .where(NotificationRow.id.in_(due), NotificationRow.id == i)
                .with_for_update(skip_locked=True)
            ).one_or_none()
            if row is None:
                continue
            row.attempts += 1
            try:
                sender.send(row.recipient, row.subject, row.body)
            except Exception as error:
                in_a_row += 1
                row.last_error = f"{type(error).__name__}: {error}"[:500]
                row.next_attempt_at = next_attempt(
                    row.created_at, row.attempts, now, _still_open(session, row.alert_id)
                )
                if row.next_attempt_at is None:
                    row.status = Status.FAILED.value
                    failed += 1
                    logger.warning("Notification %s to %s failed for good", row.id, row.recipient)
            else:
                in_a_row = 0
                row.status = Status.SENT.value
                row.sent_at = now
                row.next_attempt_at = None
                row.last_error = None
                sent += 1
        if in_a_row == FAILURES_A_PASS:
            break
    return sent, failed


def undelivered(session: Session, since: datetime) -> tuple[int, datetime | None, str | None]:
    """E-mails that failed for good since then or wait for another attempt: how many, when the
    oldest was written and the latest error."""
    row = NotificationRow
    stuck = or_(
        row.status == Status.FAILED.value,
        and_(row.status == Status.PENDING.value, row.last_error.is_not(None)),
    )
    count, oldest = session.execute(
        select(func.count(), func.min(row.created_at)).where(row.created_at > since, stuck)
    ).one()
    error = session.scalar(
        select(row.last_error).where(row.created_at > since, stuck).order_by(row.id.desc()).limit(1)
    )
    return int(count), oldest, error


def send_test(sender: Sender, to: str, public_url: str) -> None:
    sender.send(
        to,
        "[PMP] Test notification",
        f"This is a test from the Predictive Maintenance Platform.\n\nOpen PMP: {public_url}",
    )
