"""The audit log without rights of the application, and the sources of an ingest key.

- `pmp_remove_old_audit_entries` removes audit entries past their period with the owner's rights,
  and never one younger than seven years. The application's database account (`pmp migrate`,
  pmp/core/accounts.py) may call it, and has no other way to remove an entry.
- `api_key.sources`: the gateway sources an ingest key may send for. Null: all of them, as every
  key issued before.

Revision ID: 0054
Revises: 0053
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY

revision: str = "0054"
down_revision: str | None = "0053"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column(
        "api_key",
        sa.Column(
            "sources",
            ARRAY(sa.String(100)),
            comment="Gateway sources an ingest key may send for; null: all",
        ),
    )
    op.create_check_constraint("sources_not_empty", "api_key", "cardinality(sources) > 0")
    # A fixed search_path, so that no object of the caller's can take the place of ours.
    op.execute(
        """
        CREATE FUNCTION pmp_remove_old_audit_entries(cutoff timestamptz) RETURNS bigint
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        DECLARE removed bigint;
        BEGIN
            PERFORM set_config('pmp.retention', 'on', true);
            DELETE FROM public.audit_log
                WHERE ts < least(cutoff, now() - interval '7 years');
            GET DIAGNOSTICS removed = ROW_COUNT;
            PERFORM set_config('pmp.retention', 'off', true);
            RETURN removed;
        END;
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION pmp_remove_old_audit_entries(timestamptz) FROM PUBLIC")
    op.execute(
        "COMMENT ON FUNCTION pmp_remove_old_audit_entries(timestamptz) IS "
        "'Removes audit entries older than the cutoff, and never one younger than seven years'"
    )


def downgrade() -> None:
    raise NotImplementedError("Migrations are forward-only (ARC-001 §10.4)")
