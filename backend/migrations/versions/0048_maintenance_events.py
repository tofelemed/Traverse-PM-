"""Maintenance done on an equipment: what was done and when, since when the equipment was not
normal, and whether the work changed what is normal (ISO 14224 maintenance data, ISO 17359
re-baselining).

Findings already closed get their event: from the first alert, or the failure, to the last
action done, or the closing of the case.

Revision ID: 0048
Revises: 0047
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0048"
down_revision: str | None = "0047"
branch_labels: str | None = None
depends_on: str | None = None

KINDS = "'overhaul', 'repair', 'part_replaced', 'realignment', 'sensor_changed', 'other'"
SOURCE = "ck_model_review_model_review_source"  # as migration 0024 named it


def upgrade() -> None:
    op.create_table(
        "maintenance_event",
        sa.Column("id", sa.Integer(), sa.Identity(), primary_key=True),
        sa.Column("asset_id", sa.Integer(), sa.ForeignKey("asset.id"), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("fault_from", sa.DateTime(timezone=True)),
        sa.Column("start_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("end_at", sa.DateTime(timezone=True)),
        sa.Column("new_baseline", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("case_id", sa.Integer(), sa.ForeignKey("case.id", ondelete="SET NULL")),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("created_by", sa.Integer()),
        sa.UniqueConstraint("case_id", name="maintenance_event_case"),
        sa.CheckConstraint(f"kind IN ({KINDS})", name="maintenance_event_kind"),
        sa.CheckConstraint(
            "(fault_from IS NULL OR fault_from <= start_at)"
            " AND (end_at IS NULL OR start_at <= end_at)",
            name="maintenance_event_order",
        ),
    )
    op.create_index("maintenance_event_asset", "maintenance_event", ["asset_id", "start_at"])
    op.drop_constraint("kind_valid", "training_period", type_="check")
    op.create_check_constraint(
        "kind_valid",
        "training_period",
        "kind IN ('training', 'validation', 'exclusion', 'maintenance')",
    )
    op.add_column(
        "model_review",
        sa.Column(
            "maintenance_id",
            sa.Integer(),
            sa.ForeignKey("maintenance_event.id", ondelete="SET NULL"),
        ),
    )
    op.execute(f"ALTER TABLE model_review DROP CONSTRAINT {SOURCE}")
    op.execute(
        f"ALTER TABLE model_review ADD CONSTRAINT {SOURCE} "
        "CHECK (source IN ('case', 'alert', 'user', 'drift', 'maintenance'))"
    )
    op.execute(
        """
        INSERT INTO maintenance_event
            (asset_id, kind, fault_from, start_at, end_at, new_baseline, description, case_id)
        SELECT asset_id, 'repair', least(alerted, failed, done_first, ended),
               least(coalesce(failed, done_first, ended), ended), ended,
               baseline_changed, title, id
        FROM (
            SELECT c.id, c.asset_id, c.title, c.baseline_changed,
                   c.functional_failure_at AS failed,
                   (SELECT min(a.raised_at) FROM case_alert ca JOIN alert a ON a.id = ca.alert_id
                    WHERE ca.case_id = c.id) AS alerted,
                   done.first AS done_first, coalesce(done.last, c.closed_at) AS ended
            FROM "case" c
            LEFT JOIN LATERAL (
                SELECT min((data->>'done_at')::timestamptz) AS first,
                       max((data->>'done_at')::timestamptz) AS last
                FROM case_activity
                WHERE case_id = c.id AND type = 'action' AND data->>'status' = 'done'
            ) done ON true
            WHERE c.status = 'Closed' AND c.outcome = 'true_finding'
        ) closed
        """
    )


def downgrade() -> None:
    raise NotImplementedError("Migrations are forward-only (ARC-001 §10.4)")
