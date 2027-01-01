"""What the review of data intake and notification needs to know.

- ingest_source.refused_since, refused_reason: since when a source has sent only samples
  that were refused, such as those of a gateway with a wrong clock.
- alert_event.recorded_at: when the event was written. `ts` is the time of the cycle, which
  lies far back for a cycle scored late.
- The spike limit has a maximum now; larger values, which switched the rule off, become it.

Revision ID: 0042
Revises: 0041
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0042"
down_revision: str | None = "0041"
branch_labels: str | None = None
depends_on: str | None = None

_TIME = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.add_column("ingest_source", sa.Column("refused_since", _TIME))
    op.add_column("ingest_source", sa.Column("refused_reason", sa.String(30)))
    op.add_column("alert_event", sa.Column("recorded_at", _TIME))
    op.execute("UPDATE alert_event SET recorded_at = ts")
    op.alter_column("alert_event", "recorded_at", nullable=False, server_default=sa.func.now())
    op.execute(
        "UPDATE dq_rule SET params = jsonb_set(params, '{spike_pct}', '1000') "
        "WHERE jsonb_typeof(params -> 'spike_pct') = 'number' "
        "AND (params ->> 'spike_pct')::float > 1000"
    )


def downgrade() -> None:
    op.drop_column("alert_event", "recorded_at")
    op.drop_column("ingest_source", "refused_reason")
    op.drop_column("ingest_source", "refused_since")
