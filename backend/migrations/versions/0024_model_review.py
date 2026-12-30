"""Model review requests (UC-13 2a, UC-09 3a).

A request asks the model engineers to review a model's alert limits or retrain it: raised
when a case closes as a false alert, when an alert is shelved because the deviation comes
from an operating condition the training did not cover, or by hand. A new version in
service, or a model engineer's note, closes it.

Revision ID: 0024
Revises: 0023
Created: 2026-11-23
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0024"
down_revision: str | None = "0023"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "model_review",
        sa.Column("id", sa.Integer(), sa.Identity(), primary_key=True),
        sa.Column(
            "model_id", sa.Integer(), sa.ForeignKey("model.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("case_id", sa.Integer(), nullable=True),
        sa.Column("alert_id", sa.Integer(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("requested_by", sa.Integer(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_by", sa.Integer(), nullable=True),
        sa.Column("resolution", sa.Text(), nullable=True),
        sa.CheckConstraint("source IN ('case', 'alert', 'user')", name="model_review_source"),
    )
    op.create_index(
        "model_review_open",
        "model_review",
        ["model_id"],
        postgresql_where=sa.text("resolved_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("model_review_open", table_name="model_review")
    op.drop_table("model_review")
