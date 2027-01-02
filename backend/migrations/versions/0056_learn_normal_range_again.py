"""When the normal range of a calculated value's inputs is learnt next.

The range was learnt once, from whatever was stored when the value was added. It is provisional now
until it rests on a week of running. Of the values there are it is not known what theirs rests on,
so each learns it once more.

Revision ID: 0056
Revises: 0054
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0056"
down_revision: str | None = "0054"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column(
        "calculated_value",
        sa.Column(
            "learn_at",
            sa.DateTime(timezone=True),
            comment="When the normal range of the inputs is learnt next; null: it is learnt",
        ),
    )
    op.execute("UPDATE calculated_value SET learn_at = computed_until")


def downgrade() -> None:
    raise NotImplementedError("Migrations are forward-only (ARC-001 §10.4)")
