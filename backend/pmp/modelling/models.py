"""Modelling tables (migration 0005). Internal to the modelling module."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from pmp.core import Base, in_range


class Model(Base):
    __tablename__ = "model"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    asset_id: Mapped[int] = mapped_column(ForeignKey("asset.id"))
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[int | None] = mapped_column(Integer)


class ModelVersion(Base):
    __tablename__ = "model_version"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    model_id: Mapped[int] = mapped_column(ForeignKey("model.id", ondelete="RESTRICT"))
    version: Mapped[int] = mapped_column(Integer)
    algorithm: Mapped[str] = mapped_column(String(64))
    params: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    training_def: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    metrics: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    limits: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    artefact_path: Mapped[str | None] = mapped_column(Text)
    artefact_sha256: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), default="Draft")
    error: Mapped[str | None] = mapped_column(Text)
    status_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # PHI-001 §7.2: who confirmed the training periods were healthy, and when
    healthy_confirmed_by: Mapped[int | None] = mapped_column(Integer)
    healthy_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[int | None] = mapped_column(Integer)


class ModelSensor(Base):
    __tablename__ = "model_sensor"

    version_id: Mapped[int] = mapped_column(
        ForeignKey("model_version.id", ondelete="CASCADE"), primary_key=True
    )
    tag_id: Mapped[int] = mapped_column(ForeignKey("tag.id"), primary_key=True)
    position: Mapped[int] = mapped_column(Integer)
    required: Mapped[bool] = mapped_column(Boolean, default=False)


class TrainingPeriod(Base):
    __tablename__ = "training_period"
    __table_args__ = (CheckConstraint(in_range("starts_at", "ends_at"), name="times_in_range"),)

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("model_version.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(12))
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ModeFilter(Base):
    __tablename__ = "mode_filter"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("model_version.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)
    expression: Mapped[str] = mapped_column(Text)


class MaintenanceEvent(Base):
    """Work done on an equipment (migration 0048)."""

    __tablename__ = "maintenance_event"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('overhaul', 'repair', 'part_replaced', 'realignment', 'sensor_changed', "
            "'other')",
            name="maintenance_event_kind",
        ),
        CheckConstraint(
            "(fault_from IS NULL OR fault_from <= start_at)"
            " AND (end_at IS NULL OR start_at <= end_at)",
            name="maintenance_event_order",
        ),
        CheckConstraint(in_range("fault_from", "start_at", "end_at"), name="times_in_range"),
    )

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    asset_id: Mapped[int] = mapped_column(ForeignKey("asset.id"))
    kind: Mapped[str] = mapped_column(String(20))
    # since when the equipment was not normal; None: not known, or it was until the work
    fault_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    end_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # None: under way
    new_baseline: Mapped[bool] = mapped_column(Boolean, default=False)
    description: Mapped[str] = mapped_column(Text, default="")
    case_id: Mapped[int | None] = mapped_column(Integer, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[int | None] = mapped_column(Integer)


class ModelReview(Base):
    """A request for the model engineers to act on what a case or an alert taught
    (PHI-001 §13.2): review a model's limits, retrain it, or tune a sensor's data-quality
    rules. It targets a model or, for data-quality rules, a sensor."""

    __tablename__ = "model_review"
    __table_args__ = (
        CheckConstraint(
            "action IN ('limits', 'retrain', 'dq_rules', 'library')", name="action_valid"
        ),
        CheckConstraint("(model_id IS NULL) <> (tag_id IS NULL)", name="one_target"),
        CheckConstraint(
            "(action = 'dq_rules') = (tag_id IS NOT NULL)", name="action_matches_target"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    model_id: Mapped[int | None] = mapped_column(ForeignKey("model.id", ondelete="RESTRICT"))
    tag_id: Mapped[int | None] = mapped_column(ForeignKey("tag.id", ondelete="CASCADE"))
    action: Mapped[str] = mapped_column(String(10))  # limits, retrain, dq_rules or library
    source: Mapped[str] = mapped_column(String(20))  # a ReviewSource
    case_id: Mapped[int | None] = mapped_column(Integer)
    alert_id: Mapped[int | None] = mapped_column(Integer)
    maintenance_id: Mapped[int | None] = mapped_column(
        ForeignKey("maintenance_event.id", ondelete="SET NULL")
    )
    reason: Mapped[str] = mapped_column(Text)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    requested_by: Mapped[int | None] = mapped_column(Integer)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_by: Mapped[int | None] = mapped_column(Integer)
    resolution: Mapped[str | None] = mapped_column(Text)


class ModelComparison(Base):
    """A run of `pmp compare` over several models (migration 0039)."""

    __tablename__ = "model_comparison"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    model_ids: Mapped[list[int]] = mapped_column(ARRAY(Integer))
    result: Mapped[dict[str, Any]] = mapped_column(JSONB)
