"""Trip limits of a tag, beyond its DCS alarm limits (ISO 13381-1: a prognosis ends at the
failure criterion, usually the trip set point).

Revision ID: 0047
Revises: 0046
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0047"
down_revision: str | None = "0046"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column("tag", sa.Column("trip_lo", sa.Float(), nullable=True))
    op.add_column("tag", sa.Column("trip_hi", sa.Float(), nullable=True))
    op.create_check_constraint(
        "ck_tag_trip_order",
        "tag",
        "(trip_lo IS NULL OR trip_hi IS NULL OR trip_lo < trip_hi)"
        " AND (trip_hi IS NULL OR alarm_hi IS NULL OR alarm_hi < trip_hi)"
        " AND (trip_lo IS NULL OR alarm_lo IS NULL OR trip_lo < alarm_lo)",
    )


def downgrade() -> None:
    op.execute("DELETE FROM forecast WHERE threshold_kind = 'trip'")
    op.drop_constraint("ck_tag_trip_order", "tag", type_="check")
    op.drop_column("tag", "trip_hi")
    op.drop_column("tag", "trip_lo")
