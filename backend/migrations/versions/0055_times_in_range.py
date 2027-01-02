"""Times that can be read back, the true time of an audit entry, and counted samples.

- PostgreSQL keeps times outside the calendar of Python, and a list with one of them cannot be
  read by anybody. The services refuse them (pmp/core/times.py); these checks are the second line,
  on the times that a person or a program gives. What is there already is corrected, with an entry
  in the audit log: the time of a failure or an alarm becomes unknown, maintenance gets the day it
  was entered or its known end, and an outage that no day falls into is removed.
- An audit entry has the time at which it is written, not that at which its transaction began.
- The samples accepted from each source are counted by the minute, for a day: the page Live data
  asked the time-series store to count those of every tag, twice, every time it was read.

Revision ID: 0055
Revises: 0054
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0055"
down_revision: str | None = "0054"
branch_labels: str | None = None
depends_on: str | None = None

FIRST, LAST = "'1970-01-01 00:00:00+00'::timestamptz", "'10000-01-01 00:00:00+00'::timestamptz"
TIMES = {
    "case": ("dcs_alarm_at", "functional_failure_at"),
    "maintenance_event": ("fault_from", "start_at", "end_at"),
    "planned_outage": ("start_at", "end_at"),
    "training_period": ("starts_at", "ends_at"),
}


def _usable(column: str) -> str:
    return f"({column} >= {FIRST} AND {column} < {LAST})"


def _correct(table: str, entity: str, change: str, action: str) -> None:
    """Apply `change` to the rows of `wrong`, and keep what they were in the audit log."""
    unusable = " OR ".join(f"NOT {_usable(c)}" for c in TIMES[table])
    was = ", ".join(f"'{c}', {c}::text" for c in TIMES[table])
    op.execute(
        f"""
        WITH wrong AS (
            SELECT id, jsonb_build_object({was}) AS was FROM "{table}" WHERE {unusable}
        ), changed AS ({change})
        INSERT INTO audit_log (actor_type, entity, entity_id, action, before_after)
        SELECT 'system', '{entity}', w.id::text, '{action}',
               jsonb_build_object('before', w.was, 'after', NULL)
        FROM wrong w
        """
    )


def upgrade() -> None:
    _correct(
        "case",
        "case",
        f"""UPDATE "case" c SET
                dcs_alarm_at = CASE WHEN {_usable("dcs_alarm_at")} THEN dcs_alarm_at END,
                functional_failure_at =
                    CASE WHEN {_usable("functional_failure_at")} THEN functional_failure_at END
            FROM wrong w WHERE c.id = w.id""",
        "correct_times",
    )
    start = f"""CASE WHEN {_usable("start_at")} THEN start_at
                     WHEN {_usable("end_at")} THEN end_at ELSE created_at END"""
    _correct(
        "maintenance_event",
        "maintenance",
        f"""UPDATE maintenance_event m SET
                fault_from = CASE WHEN {_usable("fault_from")} THEN fault_from END,
                start_at = {start},
                end_at = CASE WHEN {_usable("end_at")} THEN end_at
                              WHEN end_at IS NOT NULL THEN {start} END
            FROM wrong w WHERE m.id = w.id""",
        "correct_times",
    )
    _correct(
        "planned_outage",
        "planned_outage",
        "DELETE FROM planned_outage o USING wrong w WHERE o.id = w.id",
        "delete",
    )
    # A version trained "from the beginning": nothing is stored from before the first day.
    last = "'9999-12-31 00:00:00+00'::timestamptz"
    op.execute(
        f"""
        UPDATE training_period SET
            starts_at = least(greatest(starts_at, {FIRST}), {last}),
            ends_at = least(greatest(ends_at, {FIRST}), {last})
        WHERE NOT ({_usable("starts_at")} AND {_usable("ends_at")})
        """
    )
    for table, columns in TIMES.items():
        op.create_check_constraint(
            "times_in_range", table, " AND ".join(_usable(column) for column in columns)
        )
    op.execute("ALTER TABLE audit_log ALTER COLUMN ts SET DEFAULT clock_timestamp()")
    op.create_table(
        "ingest_minute",
        sa.Column("source", sa.String(100), primary_key=True),
        sa.Column("slot", sa.SmallInteger, primary_key=True),
        sa.Column("minute", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted", sa.Integer, nullable=False),
    )


def downgrade() -> None:
    raise NotImplementedError("Migrations are forward-only (ARC-001 §10.4)")
