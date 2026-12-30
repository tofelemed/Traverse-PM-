"""History is protected in the database itself (data governance G9, G10, G11).

G9: removing an equipment type no longer takes its failure modes, their version history,
model templates or roles with it, and removing an asset no longer takes its cases. A
failure mode named by a closed case cannot be removed, and a role on a type cannot be
removed while tags are mapped to it. The services already refuse these; the database now
refuses them too.

G10: an alert rule needs a persistence of at least 2 cycles (PHI-001 §10).

G11: a case's status, priority and outcome are among the known values; a closed case has
an outcome, a closed or cancelled case has its closing time, and a true finding names
its confirmed failure mode.

Rows that already break a new rule are listed and the migration stops, so nothing is
changed silently.

Revision ID: 0030
Revises: 0029
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0030"
down_revision: str | None = "0029"
branch_labels: str | None = None
depends_on: str | None = None

# (table, constraint, column, referred table); each becomes RESTRICT.
FOREIGN_KEYS = [
    ("failure_mode", "fk_failure_mode_asset_type_id_asset_type", "asset_type_id", "asset_type"),
    ("model_template", "fk_model_template_asset_type_id_asset_type", "asset_type_id", "asset_type"),
    ("type_role", "fk_type_role_asset_type_id_asset_type", "asset_type_id", "asset_type"),
    ("tag_role_map", "fk_tag_role_map_type_role_id_type_role", "type_role_id", "type_role"),
    (
        "failure_mode_version",
        "fk_failure_mode_version_failure_mode_id_failure_mode",
        "failure_mode_id",
        "failure_mode",
    ),
    ("case", "fk_case_asset_id_asset", "asset_id", "asset"),
    ("case", "fk_case_confirmed_mode_id_failure_mode", "confirmed_mode_id", "failure_mode"),
]
# What each foreign key did before, for the downgrade.
PREVIOUS = {
    "fk_case_confirmed_mode_id_failure_mode": "SET NULL",
}

STATUSES = ("Open", "Investigating", "Action required", "Monitoring", "Closed", "Cancelled")
PRIORITIES = ("P1", "P2", "P3", "P4")
OUTCOMES = ("true_finding", "false_alert", "sensor_issue", "known_condition")


def _among(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{v}'" for v in values)


CASE_CHECKS = {
    "status_valid": f"status IN ({_among(STATUSES)})",
    "priority_valid": f"priority IN ({_among(PRIORITIES)})",
    "outcome_valid": f"outcome IS NULL OR outcome IN ({_among(OUTCOMES)})",
    "closed_has_outcome": "status <> 'Closed' OR outcome IS NOT NULL",
    "ended_has_time": "status NOT IN ('Closed', 'Cancelled') OR closed_at IS NOT NULL",
    "finding_has_mode": "outcome IS DISTINCT FROM 'true_finding' OR confirmed_mode_id IS NOT NULL",
}
PERSISTENCE = "2 <= persistence_n AND persistence_n <= persistence_m"

# Rows that break a new rule: (what, query returning one label per row).
VIOLATIONS = [
    (
        f"case {name.replace('_', ' ')}",
        f"SELECT 'C-' || lpad(id::text, 4, '0') FROM \"case\" WHERE NOT ({rule})",
    )
    for name, rule in CASE_CHECKS.items()
] + [
    (
        "alert rule persistence under 2 cycles",
        "SELECT 'rule ' || id || ' (' || persistence_n || ' of ' || persistence_m || ')' "
        f"FROM alert_rule WHERE NOT ({PERSISTENCE})",
    )
]


def upgrade() -> None:
    bind = op.get_bind()
    found = []
    for what, query in VIOLATIONS:
        found += [f"{what}: {row[0]}" for row in bind.execute(sa.text(query)).all()]
    if found:
        raise RuntimeError(
            "These rows break the new rules; correct them, then migrate again: " + "; ".join(found)
        )

    for table, name, column, referred in FOREIGN_KEYS:
        op.drop_constraint(name, table, type_="foreignkey")
        op.create_foreign_key(name, table, referred, [column], ["id"], ondelete="RESTRICT")

    op.drop_constraint("persistence_valid", "alert_rule", type_="check")
    op.create_check_constraint("persistence_valid", "alert_rule", PERSISTENCE)
    for name, rule in CASE_CHECKS.items():
        op.create_check_constraint(name, "case", rule)


def downgrade() -> None:
    for name in CASE_CHECKS:
        op.drop_constraint(name, "case", type_="check")
    op.drop_constraint("persistence_valid", "alert_rule", type_="check")
    op.create_check_constraint(
        "persistence_valid", "alert_rule", "1 <= persistence_n AND persistence_n <= persistence_m"
    )
    for table, name, column, referred in FOREIGN_KEYS:
        op.drop_constraint(name, table, type_="foreignkey")
        op.create_foreign_key(
            name, table, referred, [column], ["id"], ondelete=PREVIOUS.get(name, "CASCADE")
        )
