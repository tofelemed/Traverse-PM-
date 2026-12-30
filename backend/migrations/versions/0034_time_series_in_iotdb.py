"""Time series live in Apache IoTDB (ADR-0001): their tables go.

Nothing is copied. A database that still holds samples or scores in these tables is refused,
so an upgrade never deletes history.

The TimescaleDB extension itself stays where it was in use, because a connection that has
loaded it stops working when it is dropped. deploy/README.md has the command.

Revision ID: 0034
Revises: 0033
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0034"
down_revision: str | None = "0033"
branch_labels: str | None = None
depends_on: str | None = None

TABLES = ("sample", "score", "sensor_output")


def upgrade() -> None:
    connection = op.get_bind()
    used = [t for t in TABLES if connection.scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM {t})"))]
    if used:
        raise RuntimeError(
            f"The tables {', '.join(used)} still hold time series, which this version of PMP "
            "keeps in IoTDB and does not copy. Nothing was changed. Go back to the previous "
            "version, or export what you need and empty them: "
            f"TRUNCATE {', '.join(TABLES)}"
        )
    # Continuous aggregates with TimescaleDB, plain views without it (migration 0011).
    kind = connection.scalar(
        sa.text("SELECT count(*) FROM pg_extension WHERE extname = 'timescaledb'")
    )
    for table in TABLES:
        op.execute(f"DROP {'MATERIALIZED ' if kind else ''}VIEW {table}_1h")
        op.execute(f"DROP TABLE {table}")


def downgrade() -> None:
    raise NotImplementedError("Migrations are forward-only (ARC-001 §10.4)")
