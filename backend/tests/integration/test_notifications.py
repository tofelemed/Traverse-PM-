"""Notifications against PostgreSQL (plan 8.5, UC-15, FR-NOT-01, UCS §6.10).

"Done when": a P1 alert e-mails a subscriber within 2 minutes, once. The alert is the
alert-engine tests' DI rule on EQ-1 / main (criticality A), set so its first cycle raises
an Alert (P1); the notifier runs on the cycle's clock.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import text

from pmp.alerting import AlertRuleSpec, RuleKind, shelve
from pmp.api.ops import operational_alerts
from pmp.cases import Outcome, add_action, close_case, complete_action, create_case, update_case
from pmp.core import (
    Actor,
    Database,
    PlantSettingError,
    Principal,
    Role,
    RoleAssignment,
    TimeSeriesError,
    create_user,
    plant_day,
)
from pmp.notifications import (
    EventKind,
    NotificationError,
    Notifier,
    Status,
    SubscriptionSpec,
    collect_cases,
    collect_overdue,
    list_deliveries,
    list_subscriptions,
    save_subscription,
    undelivered,
)
from pmp.registry import OutageSpec, find_asset, plan_outage
from tests.integration.test_alerts import _rules, _run, _scheduler
from tests.integration.test_scoring_cycle import (  # noqa: F401  (deployed is a fixture)
    ACTOR,
    LIVE,
    deployed,
)

pytestmark = pytest.mark.integration
CYCLE = LIVE + timedelta(minutes=1)  # the first cycle the scheduler scores


class Mailbox:
    def __init__(self, failures: int = 0) -> None:
        self.sent: list[tuple[str, str, str]] = []
        self.failures = failures

    def send(self, to: str, subject: str, body: str) -> None:
        if self.failures:
            self.failures -= 1
            raise ConnectionRefusedError("relay down")
        self.sent.append((to, subject, body))


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def db(deployed: Database) -> Database:  # noqa: F811
    with deployed.session() as s:
        s.execute(text("TRUNCATE app_user RESTART IDENTITY CASCADE"))
        s.execute(text("TRUNCATE notifier_cursor, notification_log"))
        for name, role in (
            ("ana", Role.ANALYST),
            ("max", Role.MAINTENANCE),
            ("moe", Role.MODEL_ENGINEER),
            ("vic", Role.VIEWER),
        ):
            create_user(
                s,
                ACTOR,
                username=name,
                display_name=name.capitalize(),
                password="correct horse battery",
                assignments=[RoleAssignment(role)],
                email=f"{name}@plant.test",
            )
    return deployed


def actor(db: Database, username: str) -> Actor:
    with db.session() as s:
        user_id, role = s.execute(
            text(
                "SELECT u.id, r.role FROM app_user u JOIN user_role r ON r.user_id = u.id "
                "WHERE u.username = :u"
            ),
            {"u": username},
        ).one()
    return Actor.user(Principal(user_id, username, (RoleAssignment(Role(role)),)))


def subscribe(db: Database, username: str, *events: EventKind, minimum: str = "P2") -> None:
    with db.session() as s:
        save_subscription(s, actor(db, username), SubscriptionSpec(minimum, events))


def notifier(db: Database, mailbox: Mailbox, now: datetime) -> tuple[Notifier, Clock]:
    clock = Clock(now)
    return Notifier(db, mailbox, "https://pmp.test", clock=clock, settle=timedelta(0)), clock


def written_live(db: Database) -> None:
    """The scheduler of these tests has its own clock; the database writes the real time."""
    with db.session() as s:
        s.execute(text("UPDATE alert_event SET recorded_at = ts"))


def raise_p1(db: Database, *, live: bool = True) -> None:
    """DI near 30 % against an alert limit of 20, raised on the second cycle: Alert, P1."""
    _rules(db, AlertRuleSpec(RuleKind.DI, 10, 20, persistence_n=2, persistence_m=2))
    _run(_scheduler(db), 2)
    if live:
        written_live(db)


def test_a_p1_alert_emails_a_subscriber_within_2_minutes_once(db: Database) -> None:
    subscribe(db, "ana", EventKind.ALERT_RAISED, EventKind.ALERT_ESCALATED, minimum="P1")
    subscribe(db, "vic", EventKind.CASE_ASSIGNED)  # another event: no alert e-mail
    mailbox = Mailbox()
    worker, clock = notifier(db, mailbox, CYCLE - timedelta(minutes=5))
    worker.run_once()  # the first pass starts the cursors at the end: no history
    raise_p1(db)
    clock.now = CYCLE + timedelta(seconds=30)
    result = worker.run_once()
    assert (result.queued, result.sent) == (1, 1)
    ((to, subject, body),) = mailbox.sent
    assert to == "ana@plant.test"
    assert subject == "[PMP] P1 Alert raised · EQ-1 · DI"
    assert "Asset:     Site A / EQ-1" in body
    assert "Priority:  P1" in body
    assert "Top contributors: EQ1." in body
    assert "https://pmp.test/assets/" in body
    assert "?alert=" in body
    clock.now += timedelta(minutes=1)
    assert worker.run_once().sent == 0  # once
    with db.session() as s:
        (logged,) = list_deliveries(s, ACTOR)
    assert logged.status is Status.SENT
    assert logged.sent_at is not None
    assert logged.sent_at - CYCLE < timedelta(minutes=2)


def test_a_warning_is_told_only_when_it_becomes_an_alert(db: Database) -> None:
    """ISA-18.2: nobody has to respond to a warning, so it is on the watch list only."""
    subscribe(db, "ana", EventKind.ALERT_RAISED, minimum="P4")  # not the escalation as such
    subscribe(db, "max", EventKind.ALERT_RAISED, EventKind.ALERT_ESCALATED, minimum="P4")
    mailbox = Mailbox()
    worker, clock = notifier(db, mailbox, CYCLE - timedelta(minutes=5))
    worker.run_once()
    scheduler = _scheduler(db)
    _rules(db, AlertRuleSpec(RuleKind.DI, 10, 1000, persistence_n=2, persistence_m=2))
    _run(scheduler, 2)
    clock.now = CYCLE + timedelta(seconds=30)
    assert worker.run_once().queued == 0

    with db.session() as s:
        s.execute(text("UPDATE alert_rule SET alert = 20"))
    _run(scheduler, 2)
    written_live(db)
    clock.now += timedelta(minutes=2)
    assert worker.run_once().queued == 2  # one e-mail each
    assert {to for to, _, _ in mailbox.sent} == {"ana@plant.test", "max@plant.test"}
    assert "escalated to Alert" in mailbox.sent[0][1]


def test_shelved_alerts_and_history_are_not_notified(db: Database) -> None:
    subscribe(db, "ana", EventKind.ALERT_RAISED, minimum="P4")
    mailbox = Mailbox()
    worker, clock = notifier(db, mailbox, CYCLE - timedelta(minutes=5))
    worker.run_once()
    raise_p1(db)
    with db.session() as s:
        alert_id = s.execute(text("SELECT max(id) FROM alert")).scalar_one()
        shelve(
            s,
            ACTOR,
            [alert_id],
            CYCLE,
            reason="maintenance",
            duration=timedelta(hours=1),
        )
    clock.now = CYCLE + timedelta(seconds=30)
    assert worker.run_once().queued == 0  # shelved
    late, late_clock = notifier(db, mailbox, CYCLE - timedelta(minutes=5))
    with db.session() as s:
        s.execute(text("TRUNCATE notifier_cursor"))
        s.execute(text("TRUNCATE alert RESTART IDENTITY CASCADE"))
    late.run_once()
    raise_p1(db, live=False)  # written long after its time: replayed history
    late_clock.now = CYCLE + timedelta(seconds=30)
    assert late.run_once().queued == 0
    assert mailbox.sent == []


@pytest.mark.parametrize("over", [False, True])
def test_an_alert_is_still_told_after_an_interruption(db: Database, over: bool) -> None:
    subscribe(db, "ana", EventKind.ALERT_RAISED, minimum="P4")
    mailbox = Mailbox()
    worker, clock = notifier(db, mailbox, CYCLE - timedelta(minutes=5))
    worker.run_once()
    raise_p1(db)
    if over:
        with db.session() as s:
            s.execute(text("UPDATE alert SET state = 'Normal', closed_at = now()"))
    clock.now = CYCLE + timedelta(hours=2)
    worker.run_once()
    if over:
        assert mailbox.sent == []
        return
    ((_, subject, body),) = mailbox.sent
    assert "Alert raised" in subject
    assert "This e-mail is late: notification was interrupted." in body


def _outage(db: Database, start: datetime, end: datetime) -> None:
    with db.session() as s:
        asset = find_asset(s, "EQ-1")
        assert asset is not None
        plan_outage(s, ACTOR, asset.id, OutageSpec(start, end, "Overhaul"), now=start)


def test_nobody_is_told_of_an_alert_during_a_planned_outage(db: Database) -> None:
    subscribe(db, "ana", EventKind.ALERT_RAISED, minimum="P4")
    mailbox = Mailbox()
    worker, clock = notifier(db, mailbox, CYCLE - timedelta(minutes=5))
    worker.run_once()
    raise_p1(db)  # as the equipment is going down
    _outage(db, CYCLE + timedelta(seconds=10), CYCLE + timedelta(minutes=5))
    clock.now = CYCLE + timedelta(seconds=30)
    assert worker.run_once().queued == 0
    clock.now = CYCLE + timedelta(minutes=6)
    assert worker.run_once().queued == 0
    assert mailbox.sent == []


def test_an_e_mail_that_had_not_gone_out_waits_until_the_outage_is_over(db: Database) -> None:
    subscribe(db, "ana", EventKind.ALERT_RAISED, minimum="P4")
    mailbox = Mailbox(failures=1)
    worker, clock = notifier(db, mailbox, CYCLE - timedelta(minutes=5))
    worker.run_once()
    raise_p1(db)
    clock.now = CYCLE + timedelta(seconds=30)
    assert (worker.run_once().queued, mailbox.sent) == (1, [])  # the relay is away
    _outage(db, CYCLE + timedelta(seconds=40), CYCLE + timedelta(minutes=30))
    clock.now = CYCLE + timedelta(minutes=5)
    assert worker.run_once().sent == 0
    clock.now = CYCLE + timedelta(minutes=30)
    assert worker.run_once().sent == 1


def test_one_failing_step_does_not_hold_up_the_e_mails(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    import pmp.notifications.runner as runner

    subscribe(db, "ana", EventKind.ALERT_RAISED, minimum="P4")
    mailbox = Mailbox()
    worker, clock = notifier(db, mailbox, CYCLE - timedelta(minutes=5))
    worker.run_once()
    raise_p1(db)

    def away(*_: object) -> int:
        raise TimeSeriesError("cannot be reached")

    monkeypatch.setattr(runner, "collect_sources", away)
    clock.now = CYCLE + timedelta(seconds=30)
    result = worker.run_once()
    assert (result.queued, result.sent) == (1, 1)


def test_the_hourly_cap_holds_then_summarises(db: Database) -> None:
    subscribe(db, "ana", EventKind.ALERT_RAISED, minimum="P4")
    ana = actor(db, "ana")
    now = CYCLE + timedelta(seconds=30)
    with db.session() as s:  # 20 already this hour
        for i in range(20):
            s.execute(
                text(
                    "INSERT INTO notification_log (user_id, event, recipient, subject, body, "
                    "status, attempts, created_at, sent_at) VALUES (:u, 'alert_raised', "
                    "'ana@plant.test', :s, '', 'sent', 1, :t, :t)"
                ),
                {"u": ana.user_id, "s": f"[PMP] earlier {i}", "t": now - timedelta(minutes=50)},
            )
    mailbox = Mailbox()
    worker, clock = notifier(db, mailbox, CYCLE - timedelta(minutes=5))
    worker.run_once()
    raise_p1(db)
    clock.now = now
    result = worker.run_once()
    assert (result.queued, result.sent, result.summaries) == (1, 0, 0)  # held
    clock.now = now + timedelta(minutes=11)  # the earlier 20 are now over an hour old
    result = worker.run_once()
    assert (result.summaries, result.sent) == (1, 1)
    ((_, subject, body),) = mailbox.sent
    assert subject == "[PMP] 1 more notification this hour"
    assert "P1 Alert raised · EQ-1 · DI" in body
    with db.session() as s:
        held = list_deliveries(s, ACTOR, status=Status.SUMMARISED)
    assert len(held) == 1
    assert held[0].summary_id is not None


def test_a_failed_relay_is_retried_with_back_off(db: Database) -> None:
    subscribe(db, "ana", EventKind.ALERT_RAISED, minimum="P1")
    mailbox = Mailbox(failures=2)
    worker, clock = notifier(db, mailbox, CYCLE - timedelta(minutes=5))
    worker.run_once()
    raise_p1(db)
    start = CYCLE + timedelta(seconds=30)
    clock.now = start
    assert worker.run_once().sent == 0  # attempt 1 fails: retry in 1 minute
    clock.now = start + timedelta(seconds=30)
    assert worker.run_once().sent == 0  # not yet due
    clock.now = start + timedelta(minutes=1)
    assert worker.run_once().sent == 0  # attempt 2 fails: retry in 2 minutes
    clock.now = start + timedelta(minutes=3)
    assert worker.run_once().sent == 1
    with db.session() as s:
        (logged,) = list_deliveries(s, ACTOR)
    assert (logged.status, logged.attempts, logged.last_error) == (Status.SENT, 3, None)


@pytest.mark.parametrize("still_open", [True, False])
def test_an_open_alert_is_told_however_long_the_relay_is_away(
    db: Database, still_open: bool
) -> None:
    subscribe(db, "ana", EventKind.ALERT_RAISED, minimum="P1")
    worker, clock = notifier(db, Mailbox(failures=7), CYCLE - timedelta(minutes=5))
    worker.run_once()
    raise_p1(db)
    start = CYCLE + timedelta(seconds=30)
    clock.now = start
    worker.run_once()
    if not still_open:
        with db.session() as s:
            s.execute(text("UPDATE alert SET closed_at = raised_at, state = 'Normal'"))
    for minutes in (1, 3, 7, 15, 31):
        clock.now = start + timedelta(minutes=minutes)
        worker.run_once()
    with db.session() as s:
        (logged,) = list_deliveries(s, ACTOR)
        stuck, _, error = undelivered(s, CYCLE - timedelta(hours=1))
        told = [a.text for a in operational_alerts(s, clock.now) if a.kind == "mail_failed"]
    assert (stuck, error) == (1, "ConnectionRefusedError: relay down")
    assert told == [f"1 e-mail of the last 24 h could not be sent: {error}"]
    if not still_open:
        assert logged.status is Status.FAILED
        return
    assert logged.next_attempt_at == start + timedelta(minutes=61)
    clock.now = start + timedelta(minutes=61)
    worker.run_once()  # the seventh failure
    clock.now = start + timedelta(minutes=91)
    assert worker.run_once().sent == 1
    with db.session() as s:
        assert undelivered(s, CYCLE - timedelta(hours=1))[0] == 0


def test_what_was_sent_stays_sent_when_the_next_e_mail_breaks_the_worker(db: Database) -> None:
    for name in ("ana", "max", "moe"):
        subscribe(db, name, EventKind.ALERT_RAISED, minimum="P1")
    mailbox = Mailbox()
    worker, clock = notifier(db, mailbox, CYCLE - timedelta(minutes=5))
    worker.run_once()
    raise_p1(db)
    clock.now = CYCLE + timedelta(seconds=30)
    send = mailbox.send
    sent: list[str] = []

    def dies_at_the_third(to: str, subject: str, body: str) -> None:
        if len(sent) == 2:
            raise KeyboardInterrupt
        sent.append(to)
        send(to, subject, body)

    mailbox.send = dies_at_the_third  # type: ignore[method-assign]
    with pytest.raises(KeyboardInterrupt):
        worker.run_once()
    mailbox.send = send  # type: ignore[method-assign]
    assert worker.run_once().sent == 1
    assert sorted(to for to, _, _ in mailbox.sent) == [
        "ana@plant.test",
        "max@plant.test",
        "moe@plant.test",
    ]


def test_case_assignment_and_a_false_alert_review(db: Database) -> None:
    subscribe(db, "max", EventKind.CASE_ASSIGNED, minimum="P4")
    subscribe(db, "moe", EventKind.MODEL_REVIEW, minimum="P4")
    subscribe(db, "ana", EventKind.MODEL_REVIEW, minimum="P4")  # not a model engineer
    raise_p1(db)
    mailbox = Mailbox()
    worker, clock = notifier(db, mailbox, CYCLE)
    worker.run_once()
    ana, max_ = actor(db, "ana"), actor(db, "max")
    with db.session() as s:
        alert_id = s.execute(text("SELECT max(id) FROM alert")).scalar_one()
        case = create_case(s, ana, [alert_id], "Pump bearing", CYCLE)
        update_case(s, ana, case.id, assignee_id=max_.user_id, now=CYCLE)
        acting = add_action(s, max_, case.id, "Inspect", now=CYCLE)
        complete_action(s, max_, case.id, acting.actions[0].id, now=CYCLE)
        close_case(s, max_, case.id, Outcome.FALSE_ALERT, now=CYCLE)
    clock.now = CYCLE + timedelta(seconds=30)
    worker.run_once()
    sent = {(to, subject) for to, subject, _ in mailbox.sent}
    assert sent == {
        ("max@plant.test", "[PMP] C-0001 assigned to you · P1 · EQ-1"),
        ("moe@plant.test", "[PMP] Review EQ-1: C-0001 closed as a false alert"),
    }


def test_a_case_change_is_read_once_it_has_settled(db: Database) -> None:
    """Of two changes at the same moment the lower number can be committed last."""
    subscribe(db, "max", EventKind.CASE_ASSIGNED, minimum="P4")
    raise_p1(db)
    now = datetime.now(UTC)
    with db.session() as s:
        collect_cases(s, now, "https://pmp.test")  # the cursor starts here
    ana, max_ = actor(db, "ana"), actor(db, "max")
    with db.session() as s:
        alert_id = s.execute(text("SELECT max(id) FROM alert")).scalar_one()
        case = create_case(s, ana, [alert_id], "Pump bearing", now)
        update_case(s, ana, case.id, assignee_id=max_.user_id, now=now)
    with db.session() as s:
        assert collect_cases(s, now, "https://pmp.test", timedelta(hours=1)) == 0
        assert collect_cases(s, now, "https://pmp.test", timedelta(0)) == 1


def test_overdue_follows_the_date_at_the_plant(db: Database) -> None:
    """22:00 UTC on the last day of the year is New Year's morning in Dubai."""
    subscribe(db, "max", EventKind.CASE_OVERDUE, minimum="P4")
    raise_p1(db)
    ana, max_ = actor(db, "ana"), actor(db, "max")
    due = date(2026, 12, 31)
    with db.session() as s:
        alert_id = s.execute(text("SELECT max(id) FROM alert")).scalar_one()
        case = create_case(s, ana, [alert_id], "Pump bearing", CYCLE)
        update_case(s, ana, case.id, assignee_id=max_.user_id, due=due, now=CYCLE)
    evening = datetime(2026, 12, 31, 19, 0, tzinfo=UTC)
    with db.session() as s:
        assert plant_day(s, evening + timedelta(hours=3)) == date(2027, 1, 1)
        assert collect_overdue(s, evening, "https://pmp.test") == 0
        assert collect_overdue(s, evening + timedelta(hours=3), "https://pmp.test") == 1
        assert collect_overdue(s, evening + timedelta(hours=20), "https://pmp.test") == 0


def test_subscriptions_are_ones_own(db: Database) -> None:
    ana, vic = actor(db, "ana"), actor(db, "vic")
    with db.session() as s:
        mine = save_subscription(s, ana, SubscriptionSpec("P2", (EventKind.ALERT_RAISED,)))
        with pytest.raises(NotificationError, match="does not exist"):
            save_subscription(s, vic, SubscriptionSpec("P1", (EventKind.ALERT_RAISED,)), mine.id)
        with pytest.raises(NotificationError, match="already have"):
            save_subscription(s, ana, SubscriptionSpec("P2", (EventKind.ALERT_RAISED,)))
        assert list_subscriptions(s, vic) == []
        assert [x.id for x in list_subscriptions(s, ana)] == [mine.id]


def test_quiet_hours_follow_the_plant_time_zone(db: Database) -> None:
    from pmp.core import plant_time_zone, set_plant_time_zone
    from pmp.notifications.service import _quiet, current_tuning, get_preferences, set_quiet_hours

    with db.session() as s:
        ana_id = s.execute(text("SELECT id FROM app_user WHERE username = 'ana'")).scalar_one()
    ana = Actor.user(Principal(ana_id, "ana", (RoleAssignment(Role.ANALYST),)))
    evening = datetime(2026, 12, 9, 20, 30, tzinfo=UTC)  # 00:30 in Dubai, 21:30 in Berlin
    with db.session() as s:
        set_quiet_hours(s, ana, 22, 6)
        assert plant_time_zone(s) == "Asia/Dubai"  # the installation's default
        assert _quiet(s, ana_id, evening, current_tuning())
        with pytest.raises(PlantSettingError, match="not a time zone"):
            set_plant_time_zone(s, Actor.system(), "Mars/Olympus")
        set_plant_time_zone(s, Actor.system(), "Europe/Berlin")
    with db.session() as s:
        assert get_preferences(s, ana).time_zone == "Europe/Berlin"
        assert not _quiet(s, ana_id, evening, current_tuning())
