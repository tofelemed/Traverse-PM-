"""The roles Operator and Manager (front-end review, step 3; FR-SEC-01).

Revision ID: 0038
Revises: 0037
"""

from __future__ import annotations

from alembic import op

revision: str = "0038"
down_revision: str | None = "0037"
branch_labels: str | None = None
depends_on: str | None = None

ROLES = (
    "viewer",
    "operator",
    "manager",
    "analyst",
    "maintenance",
    "model_engineer",
    "administrator",
)


def upgrade() -> None:
    op.drop_constraint("ck_user_role_role", "user_role", type_="check")
    op.create_check_constraint(
        "ck_user_role_role", "user_role", "role IN (" + ", ".join(f"'{r}'" for r in ROLES) + ")"
    )


def downgrade() -> None:
    raise NotImplementedError("Migrations are forward-only (ARC-001 §10.4)")
