"""Case rules (plan 8.4, UCS §6.9, Figure 7): every transition allowed and refused."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from pmp.cases import (
    TRANSITIONS,
    Announcement,
    CaseConflictError,
    CaseError,
    CaseStatus,
    Outcome,
    announcement,
    case_number,
    check_avoided,
    check_closure,
    check_transition,
    highest_priority,
    safe_filename,
)

S = CaseStatus
PHI_13_1 = {  # PHI-001 §13.1
    (S.OPEN, S.INVESTIGATING),
    (S.OPEN, S.CANCELLED),
    (S.INVESTIGATING, S.ACTION_REQUIRED),
    (S.INVESTIGATING, S.MONITORING),
    (S.INVESTIGATING, S.CANCELLED),
    (S.ACTION_REQUIRED, S.MONITORING),
    (S.MONITORING, S.ACTION_REQUIRED),
    (S.MONITORING, S.CLOSED),
}


def test_the_transitions_are_phi_13_1_edge_for_edge() -> None:
    assert {(a, b) for a, targets in TRANSITIONS.items() for b in targets} == PHI_13_1


@pytest.mark.parametrize("current", list(S))
@pytest.mark.parametrize("target", [s for s in S if s is not S.CLOSED])
def test_every_state_change_is_allowed_or_refused(current: S, target: S) -> None:
    def attempt() -> None:
        check_transition(current, target, assigned=True, open_actions=0, reason="duplicate")

    if (current, target) in PHI_13_1:
        attempt()
    else:
        with pytest.raises(CaseConflictError):
            attempt()


def test_conditions_on_the_edges() -> None:
    with pytest.raises(CaseError, match="Assign"):
        check_transition(S.OPEN, S.INVESTIGATING, assigned=False, open_actions=0, reason=None)
    with pytest.raises(CaseError, match="reason"):
        check_transition(S.OPEN, S.CANCELLED, assigned=False, open_actions=0, reason=" ")
    with pytest.raises(CaseError, match="open actions"):
        check_transition(
            S.ACTION_REQUIRED, S.MONITORING, assigned=True, open_actions=2, reason=None
        )
    with pytest.raises(CaseError, match="Close a case with its outcome"):
        check_transition(S.MONITORING, S.CLOSED, assigned=True, open_actions=0, reason=None)


def test_closure_needs_an_outcome_and_a_mode_for_a_true_finding() -> None:
    with pytest.raises(CaseError, match="outcome"):
        check_closure(S.MONITORING, None, None)
    with pytest.raises(CaseError, match="confirmed failure mode"):
        check_closure(S.MONITORING, Outcome.TRUE_FINDING, None)
    for state in (S.OPEN, S.INVESTIGATING, S.ACTION_REQUIRED, S.CLOSED, S.CANCELLED):
        with pytest.raises(CaseConflictError):
            check_closure(state, Outcome.FALSE_ALERT, None)
    check_closure(S.MONITORING, Outcome.TRUE_FINDING, 3)
    check_closure(S.MONITORING, Outcome.SENSOR_ISSUE, None)


def test_an_avoided_event_needs_a_true_finding_work_and_no_failure() -> None:
    failed = datetime(2026, 12, 1, tzinfo=UTC)
    check_avoided(Outcome.TRUE_FINDING, None, 1)
    with pytest.raises(CaseError, match="Only a true finding"):
        check_avoided(Outcome.FALSE_ALERT, None, 1)
    with pytest.raises(CaseError, match="failed"):
        check_avoided(Outcome.TRUE_FINDING, failed, 1)
    with pytest.raises(CaseError, match="completed action"):
        check_avoided(Outcome.TRUE_FINDING, None, 0)


def test_a_failure_is_announced_alerted_late_or_missed() -> None:
    failed = datetime(2026, 12, 1, tzinfo=UTC)
    hour = timedelta(hours=1)
    assert announcement(failed - hour, None) is None
    assert announcement(None, failed) is Announcement.MISSED
    assert announcement(failed - hour, failed) is Announcement.ANNOUNCED
    assert announcement(failed, failed) is Announcement.LATE
    assert announcement(failed + hour, failed) is Announcement.LATE


def test_priority_numbers_and_file_names() -> None:
    assert highest_priority(["P3", None, "P2"]) == "P2"
    assert highest_priority([None]) == "P4"  # every alert out of service
    assert case_number(14) == "C-0014"
    assert safe_filename("C:\\temp\\..\\oil sample.pdf") == "oil sample.pdf"
    assert safe_filename("../../etc/passwd") == "passwd"
    assert safe_filename('a"<>|.txt') == "a.txt"
    assert safe_filename("..") == "attachment"


def test_diagnostic_accuracy_compares_with_the_cause_the_pages_named() -> None:
    """PHI-001 §13.2. The list of a snapshot is in the order of the pages."""
    from pmp.cases.service import named_causes

    snapshot: dict[str, Any] = {
        "models": [
            {"diagnosis": [{"mode_id": 1, "score": 40.0}, {"mode_id": 2, "score": None}]},
            {
                "diagnosis": [
                    {"mode_id": 3, "score": 80.0, "insufficient_evidence": True},
                    {"mode_id": 4, "score": 55.0},
                ]
            },
        ]
    }
    assert named_causes(snapshot) == [1, 4]  # one per model
    del snapshot["models"][0]
    assert named_causes(snapshot) == [4]  # an older snapshot: the first with enough evidence
    snapshot["models"][0]["diagnosis"] = [
        {"mode_id": 5, "score": 0.0, "insufficient_evidence": False, "supported": False},
        {"mode_id": 6, "score": 90.0, "insufficient_evidence": True, "supported": True},
    ]
    assert named_causes(snapshot) == [6]
    assert named_causes({"models": [{"diagnosis": []}]}) == []
