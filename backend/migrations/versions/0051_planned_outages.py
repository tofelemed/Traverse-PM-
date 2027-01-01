"""Planned outages of an area, a unit or an equipment: alerts beneath it are suppressed by
design while one lasts (ISA-18.2), and a model learns nothing from that time.

Revision ID: 0051
Revises: 0049
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0051"
down_revision: str | None = "0049"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "planned_outage",
        sa.Column("id", sa.Integer(), sa.Identity(), primary_key=True),
        sa.Column("asset_id", sa.Integer(), sa.ForeignKey("asset.id"), nullable=False),
        sa.Column("start_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("end_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reason", sa.String(200), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("created_by", sa.Integer()),
        sa.CheckConstraint("start_at < end_at", name="planned_outage_order"),
        sa.CheckConstraint(
            "end_at - start_at <= interval '90 days'", name="planned_outage_length"
        ),
    )
    op.create_index("planned_outage_asset", "planned_outage", ["asset_id", "start_at"])
    op.create_index("planned_outage_end", "planned_outage", ["end_at"])
    # The rule's alert was active before a planned outage and has not been seen above its
    # limits since.
    op.add_column(
        "alert_rule_state",
        sa.Column("after_outage", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.drop_constraint("kind_valid", "training_period", type_="check")
    op.create_check_constraint(
        "kind_valid",
        "training_period",
        "kind IN ('training', 'validation', 'exclusion', 'maintenance', 'outage')",
    )


def downgrade() -> None:
    raise NotImplementedError("Migrations are forward-only (ARC-001 §10.4)")
