"""Room for the state "Not running" beside the bands (pmp.scoring.outputs).

Revision ID: 0045
Revises: 0044
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0045"
down_revision: str | None = "0044"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.alter_column("runtime_status", "band", type_=sa.String(20), existing_type=sa.String(10))


def downgrade() -> None:
    op.execute("UPDATE runtime_status SET band = 'Unknown' WHERE band = 'Not running'")
    op.alter_column("runtime_status", "band", type_=sa.String(10), existing_type=sa.String(20))
