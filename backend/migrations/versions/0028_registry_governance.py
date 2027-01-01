"""Registered gateway sources, and codes unique regardless of case (data governance G2,
G3).

Every tag now names a registered gateway source: the sources tags already use, and those
ingestion has received data from, are registered here. Asset codes, equipment-type codes,
source codes and tag names (per source) become unique regardless of case. If two existing
entries differ only in case the migration stops and lists them: which one to keep is a
decision for the plant, not for a migration.

Revision ID: 0028
Revises: 0027
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0028"
down_revision: str | None = "0027"
branch_labels: str | None = None
depends_on: str | None = None

CASE_CHECKS = (
    (
        "asset codes",
        "SELECT string_agg(code, ', ') FROM asset GROUP BY lower(code) HAVING count(*) > 1",
    ),
    (
        "equipment-type codes",
        "SELECT string_agg(code, ', ') FROM asset_type GROUP BY lower(code) HAVING count(*) > 1",
    ),
    (
        "tags",
        "SELECT string_agg(source || '/' || source_name, ', ') FROM tag "
        "GROUP BY lower(source), lower(source_name) HAVING count(*) > 1",
    ),
    (
        "gateway sources",
        "SELECT string_agg(code, ', ') FROM "
        "(SELECT source AS code FROM tag UNION SELECT source FROM ingest_source) s "
        "GROUP BY lower(code) HAVING count(*) > 1",
    ),
)


def upgrade() -> None:
    bind = op.get_bind()
    clashes = []
    for what, query in CASE_CHECKS:
        clashes += [f"{what}: {row[0]}" for row in bind.execute(sa.text(query)).all()]
    if clashes:
        raise RuntimeError(
            "These differ only in capitals; rename or merge them, then migrate again: "
            + "; ".join(clashes)
        )

    op.create_table(
        "gateway_source",
        sa.Column("id", sa.Integer(), sa.Identity(), primary_key=True),
        sa.Column("code", sa.String(100), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("code", name="uq_gateway_source_code"),
    )
    op.execute(
        "INSERT INTO gateway_source (code, name) "
        "SELECT DISTINCT ON (lower(code)) code, code FROM ("
        "  SELECT source AS code FROM tag UNION SELECT source FROM ingest_source"
        ") s ORDER BY lower(code), code"
    )
    op.create_foreign_key(
        "fk_tag_source_gateway_source",
        "tag",
        "gateway_source",
        ["source"],
        ["code"],
        ondelete="RESTRICT",
    )
    op.execute("CREATE UNIQUE INDEX ux_gateway_source_code_ci ON gateway_source (lower(code))")
    op.execute("CREATE UNIQUE INDEX ux_asset_code_ci ON asset (lower(code))")
    op.execute("CREATE UNIQUE INDEX ux_asset_type_code_ci ON asset_type (lower(code))")
    op.execute(
        "CREATE UNIQUE INDEX ux_tag_source_name_ci ON tag (lower(source), lower(source_name))"
    )


def downgrade() -> None:
    op.execute("DROP INDEX ux_tag_source_name_ci")
    op.execute("DROP INDEX ux_asset_type_code_ci")
    op.execute("DROP INDEX ux_asset_code_ci")
    op.execute("DROP INDEX ux_gateway_source_code_ci")
    op.drop_constraint("fk_tag_source_gateway_source", "tag", type_="foreignkey")
    op.drop_table("gateway_source")
