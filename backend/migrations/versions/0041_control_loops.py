"""Control-loop results and instrument health from the plant's other applications.

Revision ID: 0041
Revises: 0040
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

revision: str = "0041"
down_revision: str | None = "0040"
branch_labels: str | None = None
depends_on: str | None = None

_TIME = sa.DateTime(timezone=True)


def _key(name: str, length: int = 128) -> sa.Column[str]:
    return sa.Column(name, sa.String(length), primary_key=True)


def upgrade() -> None:
    op.create_table(
        "loop_result",
        _key("site"),
        _key("loop_id"),
        sa.Column("window_end", _TIME, primary_key=True),
        sa.Column("window_start", _TIME, nullable=False),
        sa.Column("recalculated", sa.Boolean(), nullable=False),
        sa.Column("diagnosis", sa.String(100), nullable=False),
        sa.Column("severity", sa.String(20), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("grade", sa.String(20), nullable=False),
        sa.Column("control_mode", sa.String(10)),
        sa.Column("stiction_state", sa.String(20)),
        sa.Column("stiction_score", sa.Float()),
        sa.Column("recommendation", sa.Text(), nullable=False),
        sa.Column("valve_id", sa.String(128)),
        sa.Column("detail", JSONB(), nullable=False),
        sa.Column("received_at", _TIME, nullable=False),
    )
    op.create_index("ix_loop_result_window_end", "loop_result", ["window_end"])
    op.create_table(
        "instrument_state",
        _key("site"),
        _key("device_id"),
        sa.Column("tag_name", sa.String(200)),
        sa.Column("source_id", sa.String(128), nullable=False),
        sa.Column("producer_id", sa.String(128), nullable=False),
        sa.Column("producer_epoch", sa.BigInteger(), nullable=False),
        sa.Column("sequence", sa.BigInteger(), nullable=False),
        sa.Column("flags", ARRAY(sa.String(1)), nullable=False),
        sa.Column("complete", sa.Boolean(), nullable=False),
        sa.Column("collection_state", sa.String(20), nullable=False),
        sa.Column("measurement_impact", sa.String(20), nullable=False),
        sa.Column("native_status", sa.Text(), nullable=False),
        sa.Column("loop_links", JSONB(), nullable=False),
        sa.Column("observed_at", _TIME, nullable=False),
        sa.Column("verified_at", _TIME, nullable=False),
        sa.Column("changes_only", sa.Boolean(), nullable=False),
        sa.Column("scan_interval_s", sa.Float()),
        sa.Column("received_at", _TIME, nullable=False),
    )
    op.create_table(
        "instrument_condition",
        _key("site"),
        _key("device_id"),
        _key("diagnostic_id"),
        sa.Column("source", sa.String(128), nullable=False),
        sa.Column("flags", ARRAY(sa.String(1)), nullable=False),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("cause", sa.Text(), nullable=False),
        sa.Column("remedy", sa.Text(), nullable=False),
        sa.Column("measurement_impact", sa.String(20), nullable=False),
        sa.Column("severity", sa.Integer()),
        sa.Column("confidence_pct", sa.Float()),
        sa.Column("started_at", _TIME, nullable=False),
        sa.Column("ended_at", _TIME),
        sa.Column("close_reason", sa.String(40), nullable=False),
    )
    op.create_index("ix_instrument_condition_ended_at", "instrument_condition", ["ended_at"])
    op.create_table(
        "instrument_source",
        _key("site"),
        _key("source_id"),
        sa.Column("state", sa.String(20), nullable=False),
        sa.Column("since", _TIME, nullable=False),
        sa.Column("producer_epoch", sa.BigInteger(), nullable=False),
        sa.Column("published_at", _TIME, nullable=False),
    )
    op.create_table(
        "asset_loop_link",
        sa.Column(
            "asset_id",
            sa.Integer(),
            sa.ForeignKey("asset.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        _key("kind", 12),
        _key("site"),
        _key("ref"),
        sa.CheckConstraint("kind IN ('loop', 'instrument')", name="ck_asset_loop_link_kind"),
    )
