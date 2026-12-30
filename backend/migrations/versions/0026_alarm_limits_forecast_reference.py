"""Tag alarm limits, a forecast's reference operating point, and review requests that
name what to do and may target a sensor, and the DCS alarm and functional failure times of a
true finding, and who confirmed a version's training periods were healthy (PHI-001 §5.3,
§7.2, §12, §13.2).

Revision ID: 0026
Revises: 0025
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0026"
down_revision: str | None = "0025"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column("tag", sa.Column("alarm_lo", sa.Float(), nullable=True))
    op.add_column("tag", sa.Column("alarm_hi", sa.Float(), nullable=True))
    op.create_check_constraint(
        "ck_tag_alarm_order", "tag", "alarm_lo IS NULL OR alarm_hi IS NULL OR alarm_lo < alarm_hi"
    )
    op.add_column("forecast", sa.Column("reference_basis", sa.String(20), nullable=True))
    op.add_column("forecast", sa.Column("reference_value", sa.Float(), nullable=True))

    op.add_column("model_review", sa.Column("tag_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "fk_model_review_tag_id_tag", "model_review", "tag", ["tag_id"], ["id"], ondelete="CASCADE"
    )
    op.add_column("model_review", sa.Column("action", sa.String(10), nullable=True))
    op.execute(
        "UPDATE model_review SET action = CASE WHEN source = 'alert' THEN 'retrain' "
        "ELSE 'limits' END"
    )
    op.alter_column("model_review", "action", nullable=False)
    op.alter_column("model_review", "model_id", nullable=True)
    op.create_check_constraint(
        "ck_model_review_action_valid",
        "model_review",
        "action IN ('limits', 'retrain', 'dq_rules')",
    )
    op.create_check_constraint(
        "ck_model_review_one_target", "model_review", "(model_id IS NULL) <> (tag_id IS NULL)"
    )
    op.create_check_constraint(
        "ck_model_review_action_matches_target",
        "model_review",
        "(action = 'dq_rules') = (tag_id IS NOT NULL)",
    )

    op.add_column("case", sa.Column("dcs_alarm_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "case", sa.Column("functional_failure_at", sa.DateTime(timezone=True), nullable=True)
    )

    op.add_column("model_version", sa.Column("healthy_confirmed_by", sa.Integer(), nullable=True))
    op.add_column(
        "model_version",
        sa.Column("healthy_confirmed_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("model_version", "healthy_confirmed_at")
    op.drop_column("model_version", "healthy_confirmed_by")
    op.drop_column("case", "functional_failure_at")
    op.drop_column("case", "dcs_alarm_at")
    op.execute("DELETE FROM model_review WHERE tag_id IS NOT NULL")
    op.drop_constraint("ck_model_review_action_matches_target", "model_review", type_="check")
    op.drop_constraint("ck_model_review_one_target", "model_review", type_="check")
    op.drop_constraint("ck_model_review_action_valid", "model_review", type_="check")
    op.alter_column("model_review", "model_id", nullable=False)
    op.drop_column("model_review", "action")
    op.drop_constraint("fk_model_review_tag_id_tag", "model_review", type_="foreignkey")
    op.drop_column("model_review", "tag_id")
    op.drop_column("forecast", "reference_value")
    op.drop_column("forecast", "reference_basis")
    op.drop_constraint("ck_tag_alarm_order", "tag", type_="check")
    op.drop_column("tag", "alarm_hi")
    op.drop_column("tag", "alarm_lo")
