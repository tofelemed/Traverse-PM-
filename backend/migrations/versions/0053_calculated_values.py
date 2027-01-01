"""Calculated values: a tag whose samples PMP calculates from other tags with a formula of its
library, the tags it is made from, and the periods of the past still to calculate.

Revision ID: 0053
Revises: 0052
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0053"
down_revision: str | None = "0052"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "calculated_value",
        sa.Column(
            "tag_id", sa.Integer(), sa.ForeignKey("tag.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("formula", sa.String(40), nullable=False),
        sa.Column("constants", JSONB(), nullable=False),
        sa.Column("interval_s", sa.Integer(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("computed_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("grace_s", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("history_from", sa.DateTime(timezone=True)),
        sa.Column("job_id", sa.BigInteger()),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("created_by", sa.Integer()),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("updated_by", sa.Integer()),
    )
    op.create_table(
        "calculated_input",
        sa.Column(
            "tag_id",
            sa.Integer(),
            sa.ForeignKey("calculated_value.tag_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("key", sa.String(40), primary_key=True),
        sa.Column(
            "input_tag_id",
            sa.Integer(),
            sa.ForeignKey("tag.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("normal_range", sa.Float()),
        sa.Column("normal_std", sa.Float()),
        sa.Column("normal_scatter", sa.Float()),
        sa.CheckConstraint("tag_id <> input_tag_id", name="calculated_input_other"),
    )
    op.create_index("calculated_input_used", "calculated_input", ["input_tag_id"])
    op.create_table(
        "calculated_todo",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "tag_id",
            sa.Integer(),
            sa.ForeignKey("calculated_value.tag_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("from_ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("until_ts", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("from_ts < until_ts", name="calculated_todo_order"),
    )
    op.create_index("calculated_todo_tag", "calculated_todo", ["tag_id"])


def downgrade() -> None:
    raise NotImplementedError("Migrations are forward-only (ARC-001 §10.4)")
