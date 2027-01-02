"""Case tables (migration 0017). Internal to the cases module."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Identity,
    Integer,
    SmallInteger,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from pmp.core import Base, in_range


class CaseRow(Base):
    __tablename__ = "case"
    # Data governance G11 (migration 0030); the service enforces the same rules first.
    __table_args__ = (
        CheckConstraint(
            "status IN ('Open', 'Investigating', 'Action required', 'Monitoring', 'Closed', "
            "'Cancelled')",
            name="status_valid",
        ),
        CheckConstraint("priority IN ('P1', 'P2', 'P3', 'P4')", name="priority_valid"),
        CheckConstraint(
            "outcome IS NULL OR outcome IN ('true_finding', 'false_alert', 'sensor_issue', "
            "'known_condition')",
            name="outcome_valid",
        ),
        CheckConstraint("status <> 'Closed' OR outcome IS NOT NULL", name="closed_has_outcome"),
        CheckConstraint(
            "status NOT IN ('Closed', 'Cancelled') OR closed_at IS NOT NULL", name="ended_has_time"
        ),
        CheckConstraint(
            "outcome IS DISTINCT FROM 'true_finding' OR confirmed_mode_id IS NOT NULL "
            "OR mode_other IS NOT NULL",
            name="finding_has_mode",
        ),
        CheckConstraint(
            "NOT avoided OR (outcome IS NOT DISTINCT FROM 'true_finding' "
            "AND functional_failure_at IS NULL)",
            name="avoided_had_no_failure",
        ),
        CheckConstraint("lead_days BETWEEN 0 AND 365", name="lead_days_valid"),
        CheckConstraint(in_range("dcs_alarm_at", "functional_failure_at"), name="times_in_range"),
    )

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    title: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20))
    priority: Mapped[str] = mapped_column(String(2))
    priority_set: Mapped[bool] = mapped_column(Boolean, default=False)  # edited by a user
    asset_id: Mapped[int] = mapped_column(ForeignKey("asset.id", ondelete="RESTRICT"))
    assignee_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))
    due: Mapped[date | None] = mapped_column(Date)
    lead_days: Mapped[int | None] = mapped_column(SmallInteger)  # for parts and crew
    work_order: Mapped[str | None] = mapped_column(String(40))
    outcome: Mapped[str | None] = mapped_column(String(20))
    confirmed_mode_id: Mapped[int | None] = mapped_column(
        ForeignKey("failure_mode.id", ondelete="RESTRICT")
    )
    mode_other: Mapped[str | None] = mapped_column(Text)  # a mode the library does not have
    avoided: Mapped[bool] = mapped_column(Boolean, default=False)  # the analyst's judgement
    baseline_changed: Mapped[bool] = mapped_column(Boolean, default=False)
    value_estimate: Mapped[float | None] = mapped_column(Float)
    value_basis: Mapped[str | None] = mapped_column(Text)
    lessons: Mapped[str | None] = mapped_column(Text)
    cancel_reason: Mapped[str | None] = mapped_column(Text)
    review_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    # A true finding: when the DCS alarm and the functional failure came, if they did
    # (PHI-001 §13.2: early-warning lead time and avoided events).
    dcs_alarm_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    functional_failure_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[int | None] = mapped_column(Integer)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CaseAlertRow(Base):
    __tablename__ = "case_alert"

    case_id: Mapped[int] = mapped_column(
        ForeignKey("case.id", ondelete="CASCADE"), primary_key=True
    )
    alert_id: Mapped[int] = mapped_column(
        ForeignKey("alert.id", ondelete="RESTRICT"), primary_key=True
    )
    open: Mapped[bool] = mapped_column(Boolean, default=True)  # one open case per alert
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    linked_by: Mapped[int | None] = mapped_column(Integer)


class AttachmentRow(Base):
    __tablename__ = "case_attachment"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("case.id", ondelete="CASCADE"))
    filename: Mapped[str] = mapped_column(Text)
    content_type: Mapped[str] = mapped_column(Text)
    size: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    path: Mapped[str] = mapped_column(Text)  # relative to the artefact directory
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[int | None] = mapped_column(Integer)


class ActivityRow(Base):
    __tablename__ = "case_activity"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("case.id", ondelete="CASCADE"))
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    type: Mapped[str] = mapped_column(String(20))
    author_id: Mapped[int | None] = mapped_column(Integer)
    body: Mapped[str] = mapped_column(Text, default="")
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    attachment_id: Mapped[int | None] = mapped_column(
        ForeignKey("case_attachment.id", ondelete="SET NULL")
    )
