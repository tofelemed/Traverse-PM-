"""Alerting tables (migration 0005). Internal to the alerting module."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Identity,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from pmp.core import Base


class AlertRule(Base):
    __tablename__ = "alert_rule"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    model_id: Mapped[int] = mapped_column(ForeignKey("model.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(10))
    tag_id: Mapped[int | None] = mapped_column(ForeignKey("tag.id"))
    warning: Mapped[float] = mapped_column(Float)
    alert: Mapped[float] = mapped_column(Float)
    persistence_n: Mapped[int] = mapped_column(Integer, default=3)
    persistence_m: Mapped[int] = mapped_column(Integer, default=5)
    on_delay_s: Mapped[int] = mapped_column(Integer, default=0)
    deadband: Mapped[float] = mapped_column(Float, default=0.1)
    clear_cycles: Mapped[int] = mapped_column(Integer, default=5)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class VersionApproval(Base):
    """A model version's approval by a second engineer (pmp.alerting.approval)."""

    __tablename__ = "version_approval"
    __table_args__ = (
        CheckConstraint("(approved_by IS NULL) = (approved_at IS NULL)", name="approver_and_time"),
        CheckConstraint("approved_by <> requested_by", name="second_person"),
    )

    version_id: Mapped[int] = mapped_column(
        ForeignKey("model_version.id", ondelete="CASCADE"), primary_key=True
    )
    rules: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    note: Mapped[str] = mapped_column(Text, default="")
    requested_by: Mapped[int | None] = mapped_column(Integer)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    approved_by: Mapped[int | None] = mapped_column(Integer)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approval_note: Mapped[str] = mapped_column(Text, default="")


class Alert(Base):
    __tablename__ = "alert"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    rule_id: Mapped[int | None] = mapped_column(ForeignKey("alert_rule.id", ondelete="SET NULL"))
    model_id: Mapped[int] = mapped_column(ForeignKey("model.id", ondelete="RESTRICT"))
    kind: Mapped[str] = mapped_column(String(10))
    tag_id: Mapped[int | None] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(30))
    severity: Mapped[str] = mapped_column(String(10))
    priority: Mapped[str] = mapped_column(String(2))
    condition_active: Mapped[bool] = mapped_column(Boolean)
    raised_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    version_id: Mapped[int] = mapped_column(Integer)
    ack_by: Mapped[int | None] = mapped_column(Integer)
    ack_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    shelved_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    shelve_reason: Mapped[str | None] = mapped_column(Text)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    judgement: Mapped[str | None] = mapped_column(String(20))
    judged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    judged_by: Mapped[int | None] = mapped_column(Integer)
    trace: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # Of a sensor's alert that a limit beside the model holds, or last held: each source with
    # its severity and text. Null: the rule alone.
    conditions: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class AlertEvent(Base):
    __tablename__ = "alert_event"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    alert_id: Mapped[int] = mapped_column(ForeignKey("alert.id", ondelete="RESTRICT"))
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    action: Mapped[str] = mapped_column(String(30))
    from_state: Mapped[str | None] = mapped_column(String(30))
    to_state: Mapped[str] = mapped_column(String(30))
    severity: Mapped[str] = mapped_column(String(10))
    priority: Mapped[str] = mapped_column(String(2))
    user_id: Mapped[int | None] = mapped_column(Integer)
    comment: Mapped[str | None] = mapped_column(Text)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class AlertRuleState(Base):
    __tablename__ = "alert_rule_state"

    rule_id: Mapped[int] = mapped_column(
        ForeignKey("alert_rule.id", ondelete="CASCADE"), primary_key=True
    )
    levels: Mapped[list[int]] = mapped_column(JSONB)
    clear_count: Mapped[int] = mapped_column(Integer)
    condition_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_cycle: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    out_of_service: Mapped[bool] = mapped_column(Boolean, default=False)
    # When the value was last at or above a limit: an alert that was not above one since the last
    # planned outage ended with that outage (migration 0051).
    last_above: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AlertLimitState(Base):
    """The persistence of a limit beside the model, per sensor (migration 0052)."""

    __tablename__ = "alert_limit_state"
    __table_args__ = (
        CheckConstraint("source IN ('zone', 'alarm', 'startup')", name="source_valid"),
    )

    model_id: Mapped[int] = mapped_column(
        ForeignKey("model.id", ondelete="CASCADE"), primary_key=True
    )
    tag_id: Mapped[int] = mapped_column(ForeignKey("tag.id", ondelete="CASCADE"), primary_key=True)
    source: Mapped[str] = mapped_column(String(10), primary_key=True)
    levels: Mapped[list[int]] = mapped_column(JSONB)
    clear_count: Mapped[int] = mapped_column(Integer)
    condition_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_cycle: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_above: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PriorityEntry(Base):
    __tablename__ = "priority_matrix"

    criticality: Mapped[str] = mapped_column(String(1), primary_key=True)
    severity: Mapped[str] = mapped_column(String(10), primary_key=True)
    priority: Mapped[str] = mapped_column(String(2))
