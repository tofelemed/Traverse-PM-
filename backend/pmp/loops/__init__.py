"""Control loops and their instruments, as the plant's own applications judge them.

A control loop performance application (CPA) reports each loop's verdict, and an instrument
asset management system each instrument's condition (NAMUR NE 107). PMP reads both, keeps the
newest state and the history, and shows them beside its model of the equipment. They are
evidence for the user, not input of the models.

Public interface of the module (ARC-001 §4.1).
"""

from pmp.loops.messages import MessageError, as_lines
from pmp.loops.models import INSTRUMENT_CONDITION_RECORDS, LOOP_RESULT_RECORDS
from pmp.loops.service import (
    ConditionView,
    InstrumentKey,
    InstrumentStatus,
    InstrumentView,
    Links,
    LoopError,
    LoopKey,
    LoopResultView,
    LoopView,
    Outcome,
    handle_message,
    known_instruments,
    known_loops,
    links_of,
    list_instruments,
    list_loops,
    set_links,
    suggested_instruments,
    suggested_loops,
)

__all__ = [
    "INSTRUMENT_CONDITION_RECORDS",
    "LOOP_RESULT_RECORDS",
    "ConditionView",
    "InstrumentKey",
    "InstrumentStatus",
    "InstrumentView",
    "Links",
    "LoopError",
    "LoopKey",
    "LoopResultView",
    "LoopView",
    "MessageError",
    "Outcome",
    "as_lines",
    "handle_message",
    "known_instruments",
    "known_loops",
    "links_of",
    "list_instruments",
    "list_loops",
    "set_links",
    "suggested_instruments",
    "suggested_loops",
]
