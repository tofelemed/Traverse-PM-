"""Review requests from the daily drift check.

Revision ID: 0036
Revises: 0035
"""

from __future__ import annotations

from alembic import op

revision: str = "0036"
down_revision: str | None = "0035"
branch_labels: str | None = None
depends_on: str | None = None

NAME = "ck_model_review_model_review_source"


def upgrade() -> None:
    op.execute(f"ALTER TABLE model_review DROP CONSTRAINT {NAME}")
    op.execute(
        f"ALTER TABLE model_review ADD CONSTRAINT {NAME} "
        "CHECK (source IN ('case', 'alert', 'user', 'drift'))"
    )


def downgrade() -> None:
    raise NotImplementedError("Migrations are forward-only (ARC-001 §10.4)")
