"""Vibration zone boundaries of a tag, checked beside the model (ISO 20816: the magnitude is
judged as well as its change); what holds a sensor's alert when it is not the model; and until
when an equipment settles after a start.

Revision ID: 0052
Revises: 0051
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0052"
down_revision: str | None = "0051"
branch_labels: str | None = None
depends_on: str | None = None

ZONES = ("zone_ab", "zone_bc", "zone_cd")


def upgrade() -> None:
    for column in ZONES:
        op.add_column("tag", sa.Column(column, sa.Float(), nullable=True))
    op.create_check_constraint(
        "ck_tag_zone_order",
        "tag",
        "(zone_ab IS NULL OR zone_bc IS NULL OR zone_ab < zone_bc)"
        " AND (zone_bc IS NULL OR zone_cd IS NULL OR zone_bc < zone_cd)"
        " AND (zone_ab IS NULL OR zone_cd IS NULL OR zone_ab < zone_cd)"
        " AND (zone_ab > 0) IS NOT FALSE AND (zone_bc > 0) IS NOT FALSE"
        " AND (zone_cd > 0) IS NOT FALSE",
    )
    # Null: the alert's own rule alone, as in every alert so far.
    op.add_column("alert", sa.Column("conditions", postgresql.JSONB(), nullable=True))
    op.create_table(
        "alert_limit_state",
        sa.Column(
            "model_id",
            sa.Integer(),
            sa.ForeignKey("model.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "tag_id", sa.Integer(), sa.ForeignKey("tag.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("source", sa.String(10), primary_key=True),
        sa.Column("levels", postgresql.JSONB(), nullable=False),
        sa.Column("clear_count", sa.Integer(), nullable=False),
        sa.Column("condition_since", sa.DateTime(timezone=True)),
        sa.Column("last_cycle", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_above", sa.DateTime(timezone=True)),
        sa.CheckConstraint("source IN ('zone', 'alarm', 'startup')", name="source_valid"),
    )
    op.add_column(
        "runtime_status", sa.Column("settling_until", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    op.execute("DELETE FROM forecast WHERE threshold_kind = 'zone'")
    op.drop_column("runtime_status", "settling_until")
    op.drop_table("alert_limit_state")
    op.drop_column("alert", "conditions")
    op.drop_constraint("ck_tag_zone_order", "tag", type_="check")
    for column in reversed(ZONES):
        op.drop_column("tag", column)
