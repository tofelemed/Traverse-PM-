"""A model's history is protected in the database (data governance, follow-up to G9).

Removing a model no longer takes its versions, alerts, forecasts or review requests with
it, and removing an alert no longer takes its event log or its link to a case. Nothing in
the application removes models or alerts; the database now refuses it too.

Revision ID: 0031
Revises: 0030
"""

from __future__ import annotations

from alembic import op

revision: str = "0031"
down_revision: str | None = "0030"
branch_labels: str | None = None
depends_on: str | None = None

# (table, constraint, column, referred table); each was CASCADE and becomes RESTRICT.
FOREIGN_KEYS = [
    ("model_version", "fk_model_version_model_id_model", "model_id", "model"),
    ("alert", "fk_alert_model_id_model", "model_id", "model"),
    ("forecast", "fk_forecast_model_id_model", "model_id", "model"),
    ("model_review", "fk_model_review_model_id_model", "model_id", "model"),
    ("alert_event", "fk_alert_event_alert_id_alert", "alert_id", "alert"),
    ("case_alert", "fk_case_alert_alert_id_alert", "alert_id", "alert"),
]


def _set(rule: str) -> None:
    for table, name, column, referred in FOREIGN_KEYS:
        op.drop_constraint(name, table, type_="foreignkey")
        op.create_foreign_key(name, table, referred, [column], ["id"], ondelete=rule)


def upgrade() -> None:
    _set("RESTRICT")


def downgrade() -> None:
    _set("CASCADE")
