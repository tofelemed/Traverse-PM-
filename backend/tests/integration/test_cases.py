"""Cases against PostgreSQL (plan 8.4, UC-12, UC-13, FR-CAS-01 to -03).

The case is created from the alert-engine tests' DI warning on EQ-1 / main.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from pmp.cases import (
    ActionStatus,
    CaseConflictError,
    CaseError,
    CaseStatus,
    Outcome,
    add_action,
    add_attachment,
    add_comment,
    add_mode_tasks,
    assignable_people,
    change_status,
    close_case,
    complete_action,
    count_cases,
    create_case,
    get_case,
    link_alerts,
    list_actions,
    list_cases,
    open_cases_for_alerts,
    reopen_action,
    update_action,
    update_case,
)
from pmp.cases.service import CaseQuery
from pmp.core import (
    AccessDeniedError,
    Actor,
    AuditLog,
    Database,
    Principal,
    Role,
    RoleAssignment,
    create_user,
)
from pmp.diagnostics import (
    NO_DETAILS,
    Direction,
    Doer,
    MachineState,
    ModeSpec,
    Symptom,
    Task,
    WorkDetails,
    mode_history,
    save_mode,
)
from pmp.registry import sync_library
from pmp.scoring.store import ScoreRecord
from tests.integration.stored import change_scores, give_type, store_scores, stored_scores
from tests.integration.test_alerts import _raise_one, _run, _scheduler
from tests.integration.test_scoring_cycle import (  # noqa: F401  (deployed is a fixture)
    ACTOR,
    LIVE,
    deployed,
)

pytestmark = pytest.mark.integration
NOW = LIVE + timedelta(minutes=5)


@pytest.fixture
def db(deployed: Database) -> Database:  # noqa: F811
    with deployed.session() as s:
        s.execute(text("TRUNCATE app_user RESTART IDENTITY CASCADE"))
        s.execute(text('TRUNCATE "case" RESTART IDENTITY CASCADE'))
        for name, role in (
            ("ana", Role.ANALYST),
            ("max", Role.MAINTENANCE),
            ("vic", Role.VIEWER),
            ("ola", Role.OPERATOR),
        ):
            create_user(
                s,
                ACTOR,
                username=name,
                display_name=name.capitalize(),
                password="correct horse battery",
                assignments=[RoleAssignment(role)],
            )
    return deployed


def actor(db: Database, username: str) -> Actor:
    with db.session() as s:
        row = s.execute(
            text("SELECT id FROM app_user WHERE username = :u"), {"u": username}
        ).scalar_one()
        role = s.execute(
            text("SELECT role FROM user_role WHERE user_id = :u"), {"u": row}
        ).scalar_one()
    return Actor.user(Principal(row, username, (RoleAssignment(Role(role)),)))


def copy_alert(db: Database, alert_id: int) -> int:
    """A second (closed) alert of the same model, to link to a case."""
    with db.session() as s:
        return int(
            s.execute(
                text(
                    "INSERT INTO alert (rule_id, model_id, kind, tag_id, state, severity, "
                    "priority, condition_active, raised_at, version_id, trace, closed_at) "
                    "SELECT rule_id, model_id, kind, tag_id, 'Normal', 'Alert', 'P1', false, "
                    "raised_at, version_id, trace, raised_at FROM alert WHERE id = :id "
                    "RETURNING id"
                ),
                {"id": alert_id},
            ).scalar_one()
        )


def test_detect_diagnose_act_close(db: Database, tmp_path: Path) -> None:
    alert_id = _raise_one(db)  # DI warning, P2
    ana, max_ = actor(db, "ana"), actor(db, "max")
    with db.session() as s:
        audited_before = int(s.scalar(select(func.max(AuditLog.id))) or 0)
    with db.session() as s:
        case = create_case(s, ana, [alert_id], now=NOW)
    assert (case.number, case.status, case.priority) == ("C-0001", CaseStatus.OPEN, "P2")
    assert case.title == "EQ-1 DI warning"
    snapshot = case.snapshot
    (model,) = snapshot["models"]
    assert model["asset_code"] == "EQ-1"
    assert model["limits"] == {"warning": 10, "alert": 200}
    assert model["trend"]["di"]
    assert {x["source_name"] for x in model["sensors"]} >= {"EQ1.T1"}
    assert snapshot["alerts"][0]["id"] == alert_id

    with db.session() as s:
        assert open_cases_for_alerts(s, [alert_id]) == {alert_id: case.id}
        assert count_cases(s, CaseQuery(open_only=True, assets=[case.asset_id])) == 1
        with pytest.raises(CaseConflictError, match="already in open case C-0001"):
            create_case(s, ana, [alert_id], now=NOW)
        # a second alert of the asset joins the case and raises its priority to P1
        second = copy_alert(db, alert_id)
        linked = link_alerts(s, ana, case.id, [second, alert_id], now=NOW)
    assert linked.alert_ids == (alert_id, second)
    assert linked.priority == "P1"

    with db.session() as s:
        people = {p.principal.username for p in assignable_people(s, case.asset_path)}
        assert people == {"ana", "max"}  # viewers cannot work on cases
        with pytest.raises(CaseError, match="Assign the case before investigating"):
            change_status(s, ana, case.id, CaseStatus.INVESTIGATING, now=NOW)
        assigned = update_case(
            s,
            ana,
            case.id,
            assignee_id=max_.user_id,
            due=date(2026, 6, 10),
            work_order="  WO-48213  ",
            now=NOW,
        )
    assert assigned.status is CaseStatus.INVESTIGATING  # assigning starts the investigation
    assert assigned.assignee_id == max_.user_id
    assert assigned.work_order == "WO-48213"

    with db.session() as s:  # the maintenance engineer works on the case assigned to them
        add_comment(s, max_, case.id, "Oil sample: elevated iron particles.", now=NOW)
        add_attachment(s, max_, case.id, "../photo.png", "image/png", b"\x89PNG", tmp_path, now=NOW)
        acting = add_action(s, max_, case.id, "Reduce load to 85 %", owner_id=max_.user_id, now=NOW)
    assert acting.status is CaseStatus.ACTION_REQUIRED  # an action was defined
    (attachment,) = acting.attachments
    assert attachment.filename == "photo.png"
    assert (tmp_path / f"cases/{case.id}/{attachment.id}").read_bytes() == b"\x89PNG"
    (action,) = acting.actions

    with db.session() as s:
        with pytest.raises(CaseError, match="open actions"):
            change_status(s, ana, case.id, CaseStatus.MONITORING, now=NOW)
        monitoring = complete_action(s, max_, case.id, action.id, now=NOW)
    assert monitoring.status is CaseStatus.MONITORING  # the last action is done

    with db.session() as s:
        with pytest.raises(CaseError, match="outcome"):
            close_case(s, max_, case.id, None, now=NOW)
        with pytest.raises(CaseError, match="confirmed failure mode"):
            close_case(s, max_, case.id, Outcome.TRUE_FINDING, now=NOW)
        with pytest.raises(CaseError, match="does not exist"):
            close_case(s, max_, case.id, Outcome.TRUE_FINDING, 999_999, now=NOW)
        closed = close_case(
            s, max_, case.id, Outcome.FALSE_ALERT, lessons="Limits too tight", now=NOW
        )
    assert closed.status is CaseStatus.CLOSED
    assert closed.review_requested  # UC-13 2a: the model engineer is asked to review
    assert closed.snapshot == snapshot
    assert [a.body for a in closed.activities[:2]] == [
        f"Case created from alert A-{alert_id} (P2). Snapshot attached.",
        f"Linked alert A-{second}",
    ]
    assert [a.type.value for a in closed.activities] == [
        "created",
        "link",
        "update",
        "assignment",
        "state_change",
        "comment",
        "attachment",
        "action",
        "state_change",
        "update",
        "state_change",
        "closure",
        "state_change",
    ]
    with db.session() as s:
        assert open_cases_for_alerts(s, [alert_id]) == {}  # free for a new case
        assert count_cases(s, CaseQuery(open_only=True, assets=[case.asset_id])) == 0
        transitions = s.scalar(
            select(func.count())
            .select_from(AuditLog)
            .where(
                AuditLog.entity == "case",
                AuditLog.action == "transition",
                AuditLog.id > audited_before,
            )
        )
        assert transitions == 4  # FR-CAS-02: every transition is audited
        with pytest.raises(CaseConflictError):
            add_comment(s, ana, case.id, "too late", now=NOW)
        again = create_case(s, ana, [alert_id], "Second look", now=NOW)
    assert again.number == "C-0002"
    with db.session() as s:
        listed = list_cases(s, CaseQuery())
        assert [c.number for c in listed] == ["C-0002", "C-0001"]  # open first
        assert [c.number for c in list_cases(s, CaseQuery(outcome=Outcome.FALSE_ALERT))] == [
            "C-0001"
        ]


def test_the_snapshot_never_changes(db: Database) -> None:
    alert_id = _raise_one(db)
    with db.session() as s:
        case = create_case(s, ACTOR, [alert_id], now=NOW)
    _run(_scheduler(db, minutes=2), 3)  # later cycles arrive
    with db.session() as s:
        assert get_case(s, case.id).snapshot == case.snapshot
    with pytest.raises(DBAPIError, match="cannot be changed"), db.session() as s:
        s.execute(text("""UPDATE "case" SET snapshot = '{}'::jsonb"""))


def _state(db: Database, alert_id: int) -> str:
    with db.session() as s:
        return str(
            s.execute(text("SELECT state FROM alert WHERE id = :id"), {"id": alert_id}).scalar()
        )


def test_taking_an_alert_into_a_case_acknowledges_it(db: Database) -> None:
    """PHI-001 §13.1."""
    alert_id = _raise_one(db)
    with db.session() as s:
        create_case(s, actor(db, "ana"), [alert_id], now=NOW)
    assert _state(db, alert_id) == "Active-Acknowledged"


def test_a_returned_alert_taken_into_a_case_is_acknowledged_and_closes(db: Database) -> None:
    alert_id = _raise_one(db)
    with db.session() as s:
        s.execute(
            text("UPDATE alert SET state = 'RTN-Unacknowledged' WHERE id = :id"), {"id": alert_id}
        )
        case = create_case(s, actor(db, "ana"), [alert_id], now=NOW)
    assert _state(db, alert_id) == "Normal"
    with db.session() as s:
        assert get_case(s, case.id).alert_ids == (alert_id,)


def test_who_may_do_what(db: Database) -> None:
    alert_id = _raise_one(db)
    ana, max_, vic = actor(db, "ana"), actor(db, "max"), actor(db, "vic")
    with db.session() as s, pytest.raises(AccessDeniedError):
        create_case(s, max_, [alert_id], now=NOW)  # maintenance: assigned cases only
    with db.session() as s, pytest.raises(AccessDeniedError):
        create_case(s, vic, [alert_id], now=NOW)
    with db.session() as s, pytest.raises(AccessDeniedError):
        create_case(s, vic, [999_999], now=NOW)  # refused before learning it does not exist
    with db.session() as s:
        case = create_case(s, ana, [alert_id], now=NOW)
    with db.session() as s, pytest.raises(AccessDeniedError):
        add_comment(s, max_, case.id, "not mine yet", now=NOW)
    with db.session() as s, pytest.raises(CaseError, match="cannot be the assignee"):
        update_case(s, ana, case.id, assignee_id=vic.user_id, now=NOW)
    with db.session() as s, pytest.raises(CaseError, match="reason"):
        change_status(s, ana, case.id, CaseStatus.CANCELLED, now=NOW)
    with db.session() as s:
        cancelled = change_status(s, ana, case.id, CaseStatus.CANCELLED, "Duplicate", now=NOW)
    assert cancelled.status is CaseStatus.CANCELLED
    assert cancelled.cancel_reason == "Duplicate"
    with db.session() as s, pytest.raises(CaseConflictError, match="cannot go from"):
        change_status(s, ana, case.id, CaseStatus.INVESTIGATING, now=NOW)


def test_an_operator_adds_a_comment_to_a_case_and_nothing_else(db: Database) -> None:
    alert_id = _raise_one(db)
    ana, ola = actor(db, "ana"), actor(db, "ola")
    with db.session() as s:
        case = create_case(s, ana, [alert_id], now=NOW)
        seen = add_comment(s, ola, case.id, "Noise at the drive end since 06:00", now=NOW)
    assert (seen.activities[-1].body, seen.activities[-1].author_id) == (
        "Noise at the drive end since 06:00",
        ola.user_id,
    )
    with db.session() as s, pytest.raises(AccessDeniedError):
        add_action(s, ola, case.id, "Change the oil", now=NOW)
    with db.session() as s, pytest.raises(AccessDeniedError):
        change_status(s, ola, case.id, CaseStatus.INVESTIGATING, now=NOW)


def test_the_action_owner_marks_their_own_action_done(db: Database) -> None:
    alert_id = _raise_one(db)
    ana, max_ = actor(db, "ana"), actor(db, "max")
    with db.session() as s:
        case = create_case(s, ana, [alert_id], now=NOW)
        add_action(s, ana, case.id, "Take an oil sample", owner_id=max_.user_id, now=NOW)
        both = add_action(s, ana, case.id, "Check the coupling", now=NOW)
    owned, other = both.actions
    with db.session() as s, pytest.raises(AccessDeniedError):
        complete_action(s, max_, case.id, other.id, now=NOW)  # not assigned, not the owner
    with db.session() as s, pytest.raises(AccessDeniedError):
        add_comment(s, max_, case.id, "the case is still not theirs", now=NOW)
    with db.session() as s:
        done = complete_action(s, max_, case.id, owned.id, now=NOW)
    assert [a.status for a in done.actions] == [ActionStatus.DONE, ActionStatus.OPEN]
    assert done.status is not CaseStatus.MONITORING  # one action is still open


def test_an_action_marked_done_by_mistake_is_opened_again(db: Database) -> None:
    alert_id = _raise_one(db)
    ana, max_ = actor(db, "ana"), actor(db, "max")
    with db.session() as s:
        case = create_case(s, ana, [alert_id], now=NOW)
        update_case(s, ana, case.id, assignee_id=ana.user_id, now=NOW)
        acting = add_action(s, ana, case.id, "Take an oil sample", owner_id=max_.user_id, now=NOW)
        (action,) = acting.actions
        done = complete_action(s, max_, case.id, action.id, now=NOW)
        assert (acting.status, done.status) == (CaseStatus.ACTION_REQUIRED, CaseStatus.MONITORING)
    with db.session() as s:
        opened = reopen_action(s, max_, case.id, action.id, now=NOW)
    (again,) = opened.actions
    assert (again.status, again.done_at) == (ActionStatus.OPEN, None)
    assert opened.status is CaseStatus.ACTION_REQUIRED
    assert "Action reopened: Take an oil sample" in [a.body for a in opened.activities]
    with db.session() as s, pytest.raises(CaseConflictError, match="not done"):
        reopen_action(s, max_, case.id, action.id, now=NOW)


def test_a_change_made_meanwhile_is_not_replaced_without_notice(db: Database) -> None:
    alert_id = _raise_one(db)
    ana, eng = actor(db, "ana"), actor(db, "ana")
    with db.session() as s:
        case = create_case(s, ana, [alert_id], now=NOW)
        update_case(s, eng, case.id, work_order="WO-1", now=NOW)
    with (
        db.session() as s,
        pytest.raises(CaseConflictError, match="Work order was changed meanwhile, to: WO-1"),
    ):
        update_case(s, ana, case.id, work_order="WO-2", seen={"work_order": None}, now=NOW)
    with db.session() as s:
        seen = {"work_order": "WO-1"}
        saved = update_case(s, ana, case.id, work_order="WO-2", seen=seen, now=NOW)
    assert (saved.work_order, saved.activities[-1].body) == ("WO-2", "Work order WO-2")


def test_the_action_plan_lists_open_actions_by_date_and_ends_with_the_case(db: Database) -> None:
    alert_id = _raise_one(db)
    ana, max_ = actor(db, "ana"), actor(db, "max")
    with db.session() as s:
        case = create_case(s, ana, [alert_id], now=NOW)
        add_action(s, ana, case.id, "No date", now=NOW)
        add_action(s, ana, case.id, "Later", due=date(2026, 12, 9), now=NOW)
        both = add_action(s, ana, case.id, "Sooner", due=date(2026, 12, 20), now=NOW)
    sooner = both.actions[-1]
    with db.session() as s, pytest.raises(AccessDeniedError):
        update_action(s, max_, case.id, sooner.id, due=None, now=NOW)  # not their case
    with db.session() as s:
        after = update_action(
            s, ana, case.id, sooner.id, owner_id=max_.user_id, due=date(2026, 12, 1), now=NOW
        )
    assert after.activities[-1].body == "Action planned: Sooner (owner Max, due 2026-12-01)"

    def plan(status: ActionStatus | None = ActionStatus.OPEN) -> list[str]:
        with db.session() as s:
            return [p.action.description for p in list_actions(s, [case.asset_id], status)]

    assert plan() == ["Sooner", "Later", "No date"]
    with db.session() as s:
        complete_action(s, max_, case.id, sooner.id, now=NOW)
    with db.session() as s, pytest.raises(CaseConflictError, match="already done"):
        update_action(s, ana, case.id, sooner.id, due=None, now=NOW)
    assert plan() == ["Later", "No date"]
    assert plan(ActionStatus.DONE) == ["Sooner"]
    with db.session() as s:
        change_status(s, ana, case.id, CaseStatus.CANCELLED, "Duplicate", now=NOW)
    assert plan() == []  # nothing is left to plan
    assert plan(None) == ["Sooner"]


def test_an_action_says_what_its_work_takes(db: Database) -> None:
    alert_id = _raise_one(db)
    ana = actor(db, "ana")
    with db.session() as s:
        sync_library(s)
        give_type(s, "centrifugal_pump")
        mode = save_mode(
            s, ACTOR, "centrifugal_pump",
            ModeSpec(
                "test_wear", "Wear", (Symptom("de_vibration", Direction.UP, 1),),
                (
                    Task("Replace", WorkDetails(Doer.MAINTENANCE, MachineState.STOPPED, "Seal", 6)),
                    Task("Look"),
                ),
            ),
        )  # fmt: skip
        case = create_case(s, ana, [alert_id], now=NOW)
        replace_, look = add_mode_tasks(s, ana, case.id, mode.id, now=NOW).actions
    assert replace_.details == mode.spec.tasks[0].details  # copied with the task
    assert look.details == NO_DETAILS
    with db.session() as s:
        after = update_action(
            s, ana, case.id, replace_.id, details={"hours": 4.5, "parts": None}, now=NOW
        )
    assert after.actions[0].details == WorkDetails(Doer.MAINTENANCE, MachineState.STOPPED, "", 4.5)
    assert after.activities[-1].body == "Action planned: Replace (parts not known, hours 4.5)"
    with db.session() as s:
        after = update_action(s, ana, case.id, replace_.id, details={"hours": 16.0}, now=NOW)
    assert after.activities[-1].body == "Action planned: Replace (hours 16)"
    with db.session() as s:
        (planned, _) = list_actions(s, [case.asset_id])
        assert planned.action.details.hours == 16
        assert mode_history(s, mode.id)[0].spec == mode.spec  # the library keeps its own
    with db.session() as s, pytest.raises(CaseError, match="above 0"):
        add_action(s, ana, case.id, "x", details={"hours": -1}, now=NOW)


def test_attachments_are_limited_to_20_mb(db: Database, tmp_path: Path) -> None:
    alert_id = _raise_one(db)
    with db.session() as s:
        case = create_case(s, ACTOR, [alert_id], now=NOW)
        with pytest.raises(CaseError, match="20 MB"):
            add_attachment(
                s, ACTOR, case.id, "big.bin", "", b"0" * (20 * 1024 * 1024 + 1), tmp_path
            )


@pytest.mark.parametrize(
    ("change", "refused_by"),
    [
        ("UPDATE \"case\" SET status = 'Done' WHERE id = :id", "status_valid"),
        ("UPDATE \"case\" SET priority = 'P9' WHERE id = :id", "priority_valid"),
        ("UPDATE \"case\" SET outcome = 'fixed' WHERE id = :id", "outcome_valid"),
        (
            "UPDATE \"case\" SET status = 'Closed', closed_at = now() WHERE id = :id",
            "closed_has_outcome",
        ),
        ("UPDATE \"case\" SET status = 'Cancelled' WHERE id = :id", "ended_has_time"),
        ("UPDATE \"case\" SET outcome = 'true_finding' WHERE id = :id", "finding_has_mode"),
        ('UPDATE "case" SET avoided = true WHERE id = :id', "avoided_had_no_failure"),
        ("UPDATE alert SET judgement = 'unsure'", "judgement_valid"),
        (  # an asset nothing but the case refers to
            "INSERT INTO asset (code, name, level, path) VALUES ('SPARE', 'Spare', 1, 'SPARE'); "
            "UPDATE \"case\" SET asset_id = (SELECT id FROM asset WHERE code = 'SPARE') "
            "WHERE id = :id; "
            "DELETE FROM asset WHERE code = 'SPARE'",
            "fk_case_asset_id_asset",
        ),
        ("UPDATE alert_rule SET persistence_n = 1", "persistence_valid"),
        ("DELETE FROM model", "fk_(model_version|alert|forecast|model_review)_model_id_model"),
        (
            "DELETE FROM alert WHERE id IN (SELECT alert_id FROM case_alert WHERE case_id = :id)",
            "fk_(alert_event|case_alert)_alert_id_alert",
        ),
    ],
)
def test_the_database_refuses_what_the_service_refuses(
    db: Database, change: str, refused_by: str
) -> None:
    """Data governance G9 to G11: a case, its asset, its alerts, the models and the alert
    rules stay valid even when written around the service."""
    alert_id = _raise_one(db)
    with db.session() as s:
        case = create_case(s, ACTOR, [alert_id], now=NOW)
    *setup, refused = change.split("; ")
    with db.session() as s:
        for statement in setup:
            s.execute(text(statement), {"id": case.id})
    with db.session() as s, pytest.raises(DBAPIError, match=refused_by):
        s.execute(text(refused), {"id": case.id})


def test_the_snapshot_takes_the_last_cycle_with_data(db: Database) -> None:
    """When data stops, the newest cycles hold no usable sensor; the case's evidence comes
    from the last cycle that had a Deviation Index, and says when it was (PHI-001 §13.1)."""
    alert_id = _raise_one(db)
    newest = [r for r in stored_scores(db) if r.di is not None][-1]
    last = newest.ts
    stopped = ScoreRecord(
        newest.model_id,
        newest.version_id,
        last,
        "Insufficient data",
        "Unknown",
        None,
        None,
        0.0,
        None,
        "Required sensor not usable",
    )
    # three cycles after the data stopped
    store_scores(db, [replace(stopped, ts=last + timedelta(minutes=m)) for m in (1, 2, 3)])
    with db.session() as s:
        case = create_case(s, ACTOR, [alert_id], now=NOW + timedelta(minutes=10))
    (model,) = case.snapshot["models"]
    assert model["at"] == last.isoformat()
    assert any(x["contribution"] for x in model["sensors"])


def test_the_snapshot_says_how_much_of_the_alert_was_outside_the_training_range(
    db: Database,
) -> None:
    """PHI-001 §15: an alert raised outside the operating range the model learnt may be a new
    operating state, not a fault; the case keeps the share of its cycles that were."""
    alert_id = _raise_one(db)
    with db.session() as s:
        query = text("SELECT raised_at FROM alert WHERE id = :a")
        raised = s.execute(query, {"a": alert_id}).scalar_one()
    change_scores(db, lambda r: replace(r, envelope_flag=r.ts >= raised))
    with db.session() as s:
        case = create_case(s, ACTOR, [alert_id], now=NOW)
    (model,) = case.snapshot["models"]
    assert model["outside_envelope"] == 1.0
