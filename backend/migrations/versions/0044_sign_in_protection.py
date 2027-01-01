"""Failed sign-ins per address, and wrong current passwords per session (pmp.core.users).

Revision ID: 0044
Revises: 0043
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0044"
down_revision: str | None = "0043"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column(
        "user_session",
        sa.Column("wrong_passwords", sa.Integer, nullable=False, server_default="0"),
    )
    op.create_table(
        "sign_in_failure",
        sa.Column("user_id", sa.Integer, nullable=False),
        sa.Column("address", sa.String(45), nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("locked_until", sa.DateTime(timezone=True)),
        sa.PrimaryKeyConstraint("user_id", "address", name="pk_sign_in_failure"),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["app_user.id"],
            name="fk_sign_in_failure_user_id_app_user",
            ondelete="CASCADE",
        ),
    )


def downgrade() -> None:
    op.drop_table("sign_in_failure")
    op.drop_column("user_session", "wrong_passwords")
