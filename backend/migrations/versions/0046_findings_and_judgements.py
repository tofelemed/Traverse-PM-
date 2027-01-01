"""What a case and an alert turned out to be: the judgement of an alert, and of a case the
avoided event, a mode outside the library, the basis of its value and the changed baseline.

Alerts of cases already closed take their judgement from the outcome. Findings already
closed are not marked as avoided: nobody was asked.

Revision ID: 0046
Revises: 0045
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0046"
down_revision: str | None = "0045"
branch_labels: str | None = None
depends_on: str | None = None

WITH_MODE = "outcome IS DISTINCT FROM 'true_finding' OR confirmed_mode_id IS NOT NULL"
AVOIDED = (
    "NOT avoided OR (outcome IS NOT DISTINCT FROM 'true_finding' AND functional_failure_at IS NULL)"
)
ACTION_VALID = "ck_model_review_action_valid"  # as migration 0026 named it
ACTIONS = "'limits', 'retrain', 'dq_rules'"
JUDGEMENTS = "'real', 'false', 'sensor_issue', 'known_condition', 'outage'"


def upgrade() -> None:
    op.add_column(
        "case", sa.Column("avoided", sa.Boolean(), nullable=False, server_default=sa.false())
    )
    op.add_column(
        "case",
        sa.Column("baseline_changed", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("case", sa.Column("mode_other", sa.Text()))
    op.add_column("case", sa.Column("value_basis", sa.Text()))
    op.drop_constraint("finding_has_mode", "case", type_="check")
    op.create_check_constraint("finding_has_mode", "case", f"{WITH_MODE} OR mode_other IS NOT NULL")
    op.create_check_constraint("avoided_had_no_failure", "case", AVOIDED)
    op.drop_constraint(ACTION_VALID, "model_review", type_="check")
    op.create_check_constraint(ACTION_VALID, "model_review", f"action IN ({ACTIONS}, 'library')")
    op.add_column("alert", sa.Column("judgement", sa.String(20)))
    op.add_column("alert", sa.Column("judged_at", sa.DateTime(timezone=True)))
    op.add_column("alert", sa.Column("judged_by", sa.Integer()))
    op.create_check_constraint(
        "judgement_valid", "alert", f"judgement IS NULL OR judgement IN ({JUDGEMENTS})"
    )
    op.execute(
        """
        UPDATE alert SET judged_at = last.closed_at, judgement = CASE last.outcome
            WHEN 'true_finding' THEN 'real' WHEN 'false_alert' THEN 'false' ELSE last.outcome END
        FROM (
            SELECT DISTINCT ON (ca.alert_id) ca.alert_id, c.outcome, c.closed_at
            FROM case_alert ca JOIN "case" c ON c.id = ca.case_id
            WHERE c.status = 'Closed' AND c.outcome IS NOT NULL
            ORDER BY ca.alert_id, c.closed_at DESC
        ) last
        WHERE alert.id = last.alert_id
        """
    )
    op.create_index(
        "alert_to_judge",
        "alert",
        ["model_id"],
        postgresql_where=sa.text(
            "judgement IS NULL AND severity = 'Alert' AND NOT condition_active"
        ),
    )
    op.add_column("plant_setting", sa.Column("currency", sa.String(3)))
    op.alter_column("plant_setting", "time_zone", nullable=True)


def downgrade() -> None:
    outside = op.get_bind().scalar(sa.text(f'SELECT count(*) FROM "case" WHERE NOT ({WITH_MODE})'))
    if outside:
        raise RuntimeError(f"{outside} closed cases name a failure mode outside the library")
    op.execute("DELETE FROM model_review WHERE action = 'library'")
    op.drop_constraint(ACTION_VALID, "model_review", type_="check")
    op.create_check_constraint(ACTION_VALID, "model_review", f"action IN ({ACTIONS})")
    op.execute("DELETE FROM plant_setting WHERE time_zone IS NULL")
    op.alter_column("plant_setting", "time_zone", nullable=False)
    op.drop_column("plant_setting", "currency")
    op.drop_index("alert_to_judge", table_name="alert")
    op.drop_constraint("judgement_valid", "alert", type_="check")
    for column in ("judged_by", "judged_at", "judgement"):
        op.drop_column("alert", column)
    op.drop_constraint("avoided_had_no_failure", "case", type_="check")
    op.drop_constraint("finding_has_mode", "case", type_="check")
    op.create_check_constraint("finding_has_mode", "case", WITH_MODE)
    for column in ("value_basis", "mode_other", "baseline_changed", "avoided"):
        op.drop_column("case", column)
