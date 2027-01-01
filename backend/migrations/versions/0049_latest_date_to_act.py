"""Days needed for parts and crew, of a failure mode and of a case: the forecast less these is
the latest date to act (on-condition maintenance must fit in the P-F interval, SAE JA1011).

Revision ID: 0049
Revises: 0048
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0049"
down_revision: str | None = "0048"
branch_labels: str | None = None
depends_on: str | None = None

TABLES = ("failure_mode", "case")


def upgrade() -> None:
    for table in TABLES:
        op.add_column(table, sa.Column("lead_days", sa.SmallInteger(), nullable=True))
        op.create_check_constraint(
            f"ck_{table}_lead_days_valid", table, "lead_days BETWEEN 0 AND 365"
        )


def downgrade() -> None:
    for table in TABLES:
        op.drop_constraint(f"ck_{table}_lead_days_valid", table, type_="check")
        op.drop_column(table, "lead_days")
