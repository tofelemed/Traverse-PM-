"""Warnings need no acknowledgement (watch list, ISA-18.2): close those that only waited
for one.

Revision ID: 0037
Revises: 0036
"""

from __future__ import annotations

from alembic import op

revision: str = "0037"
down_revision: str | None = "0036"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.execute(
        """
        WITH closed AS (
            UPDATE alert SET state = 'Normal', closed_at = now()
            WHERE severity = 'Warning' AND state = 'RTN-Unacknowledged'
            RETURNING id, severity, priority
        )
        INSERT INTO alert_event (alert_id, ts, action, from_state, to_state, severity, priority)
        SELECT id, now(), 'warning_over', 'RTN-Unacknowledged', 'Normal', severity, priority
        FROM closed
        """
    )


def downgrade() -> None:
    raise NotImplementedError("Migrations are forward-only (ARC-001 §10.4)")
