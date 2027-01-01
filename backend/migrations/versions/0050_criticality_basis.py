"""The reason for an equipment's criticality: what its failure would do for safety, environment,
production and repair cost, and whether a spare is installed (ISO 17359: criticality assessment).

Revision ID: 0050
Revises: 0049
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0050"
down_revision: str | None = "0049"
branch_labels: str | None = None
depends_on: str | None = None

CONSEQUENCES = ("safety", "environment", "production", "repair_cost")


def upgrade() -> None:
    for column in CONSEQUENCES:
        op.add_column("asset", sa.Column(column, sa.String(6), nullable=True))
    op.add_column("asset", sa.Column("spare_installed", sa.Boolean(), nullable=True))
    op.add_column("asset", sa.Column("criticality_reason", sa.Text(), nullable=True))
    op.create_check_constraint(
        "ck_asset_consequence_valid",
        "asset",
        " AND ".join(f"{c} IN ('High', 'Medium', 'Low')" for c in CONSEQUENCES),
    )


def downgrade() -> None:
    op.drop_constraint("ck_asset_consequence_valid", "asset", type_="check")
    for column in (*CONSEQUENCES, "spare_installed", "criticality_reason"):
        op.drop_column("asset", column)
