"""What the pages read most often, kept where it can be read quickly.

- runtime_status.band, di, health: the latest score of each model beside its status, so a
  list does not ask the time-series store for it. Empty until the first cycle after the
  upgrade; until then the score itself is read.
- tag_coverage: how much is stored per tag, written when the hourly roll-up is brought up to
  date. Empty until then; it is read from the roll-up instead.
- Indexes for what grows with time: alerts raised or closed in a period, and one kind of
  entry in the audit log.

Revision ID: 0043
Revises: 0042
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0043"
down_revision: str | None = "0042"
branch_labels: str | None = None
depends_on: str | None = None

_TIME = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.add_column("runtime_status", sa.Column("band", sa.String(10)))
    op.add_column("runtime_status", sa.Column("di", sa.Float))
    op.add_column("runtime_status", sa.Column("health", sa.Float))
    op.create_table(
        "tag_coverage",
        sa.Column(
            "tag_id",
            sa.Integer,
            sa.ForeignKey("tag.id", ondelete="CASCADE", name="fk_tag_coverage_tag_id_tag"),
            primary_key=True,
        ),
        sa.Column("first_ts", _TIME, nullable=False),
        sa.Column("last_ts", _TIME, nullable=False),
        sa.Column("samples", sa.BigInteger, nullable=False),
        sa.Column("gaps", sa.Integer, nullable=False),
    )
    op.create_index("ix_alert_raised_at", "alert", ["raised_at"])
    op.create_index("ix_alert_closed_at", "alert", ["closed_at"])
    op.create_index("ix_audit_log_action_id", "audit_log", ["action", "id"])


def downgrade() -> None:
    op.drop_index("ix_audit_log_action_id", "audit_log")
    op.drop_index("ix_alert_closed_at", "alert")
    op.drop_index("ix_alert_raised_at", "alert")
    op.drop_table("tag_coverage")
    op.drop_column("runtime_status", "health")
    op.drop_column("runtime_status", "di")
    op.drop_column("runtime_status", "band")
