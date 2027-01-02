"""The repairs of closed cases that were recorded as ended before the equipment failed.

The work of a true finding ended with the last action done, also when that was done before the
failure: the run to failure, the failure and its repair were then left in the training of a
model. Such a repair now lasts from the failure to the closing of its case.

Revision ID: 0057
Revises: 0054
"""

from __future__ import annotations

from alembic import op

revision: str = "0057"
down_revision: str | None = "0054"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE maintenance_event m
        SET start_at = c.functional_failure_at, end_at = c.closed_at
        FROM "case" c
        WHERE c.id = m.case_id
          AND m.end_at < c.functional_failure_at
          AND c.functional_failure_at <= c.closed_at
        """
    )


def downgrade() -> None:
    raise NotImplementedError("Migrations are forward-only (ARC-001 §10.4)")
