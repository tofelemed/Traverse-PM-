"""Registry tables (ARC-001 §6.2): asset, tag, asset_type, role, type_role, tag_role_map,
planned_outage.

Roles are one plant-wide catalogue: a role (main_bearing_temp, say) means the same
measurement, in the same quantity, on every equipment type that uses it, so failure modes
and templates written for it can be shared. A type lists the catalogue roles it uses.

These classes are internal to the registry module. Other modules use the views and
functions exported from pmp.registry, never these tables.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.types import UserDefinedType

from pmp.core import Base, in_range


class Ltree(UserDefinedType[str]):
    """PostgreSQL ltree path, e.g. '1.4.17'. Values travel as plain strings."""

    cache_ok = True

    def get_col_spec(self, **kw: Any) -> str:
        return "LTREE"

    def bind_expression(self, bindvalue: Any) -> ColumnElement[str]:
        # Convert explicitly so inserts never depend on the driver's type guessing.
        return func.text2ltree(bindvalue, type_=self)


class AssetType(Base):
    __tablename__ = "asset_type"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    code: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    iso_class: Mapped[str | None] = mapped_column(String(8))  # ISO 14224 equipment class
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Role(Base):
    """A catalogue role: what one sensor measures, in which quantity."""

    __tablename__ = "role"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    code: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    quantity: Mapped[str] = mapped_column(String(40))
    unit: Mapped[str] = mapped_column(String(20))  # default unit, a units-list symbol
    description: Mapped[str] = mapped_column(Text, default="")
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class TypeRole(Base):
    """A catalogue role used by an equipment type."""

    __tablename__ = "type_role"
    __table_args__ = (UniqueConstraint("asset_type_id", "role_id"),)

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    asset_type_id: Mapped[int] = mapped_column(ForeignKey("asset_type.id", ondelete="RESTRICT"))
    role_id: Mapped[int] = mapped_column(ForeignKey("role.id", ondelete="RESTRICT"))


class GatewaySource(Base):
    """A registered gateway or historian connection that sends samples (data governance
    G3). Every tag names one, so a mistyped source cannot create a tag that never receives
    data."""

    __tablename__ = "gateway_source"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    code: Mapped[str] = mapped_column(String(100), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Asset(Base):
    __tablename__ = "asset"
    __table_args__ = (
        CheckConstraint("level BETWEEN 1 AND 5", name="level_valid"),
        CheckConstraint("criticality IN ('A', 'B', 'C')", name="criticality_valid"),
        CheckConstraint(
            "safety IN ('High', 'Medium', 'Low') AND environment IN ('High', 'Medium', 'Low')"
            " AND production IN ('High', 'Medium', 'Low')"
            " AND repair_cost IN ('High', 'Medium', 'Low')",
            name="consequence_valid",
        ),
        Index("ix_asset_path_gist", "path", postgresql_using="gist"),
        Index("ix_asset_parent_id", "parent_id"),
    )

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("asset.id"))
    code: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    level: Mapped[int] = mapped_column(Integer)
    path: Mapped[str] = mapped_column(Ltree, unique=True)
    asset_type_id: Mapped[int | None] = mapped_column(ForeignKey("asset_type.id"))
    criticality: Mapped[str | None] = mapped_column(String(1))
    # The reason for the class: what a failure would do, and whether a spare is installed.
    safety: Mapped[str | None] = mapped_column(String(6))
    environment: Mapped[str | None] = mapped_column(String(6))
    production: Mapped[str | None] = mapped_column(String(6))
    repair_cost: Mapped[str | None] = mapped_column(String(6))
    spare_installed: Mapped[bool | None] = mapped_column(Boolean)
    criticality_reason: Mapped[str | None] = mapped_column(Text)  # for another class
    description: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class PlannedOutage(Base):
    """A time an area, a unit or an equipment is out by plan, with all beneath it."""

    __tablename__ = "planned_outage"
    __table_args__ = (
        CheckConstraint("start_at < end_at", name="planned_outage_order"),
        CheckConstraint("end_at - start_at <= interval '90 days'", name="planned_outage_length"),
        CheckConstraint(in_range("start_at", "end_at"), name="times_in_range"),
        Index("planned_outage_asset", "asset_id", "start_at"),
        Index("planned_outage_end", "end_at"),
    )

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    asset_id: Mapped[int] = mapped_column(ForeignKey("asset.id"))
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[int | None] = mapped_column(Integer)


class Tag(Base):
    __tablename__ = "tag"
    __table_args__ = (
        UniqueConstraint("source", "source_name"),
        CheckConstraint("range_lo < range_hi", name="range_valid"),
        CheckConstraint("interval_s > 0", name="interval_positive"),
        CheckConstraint(
            "alarm_lo IS NULL OR alarm_hi IS NULL OR alarm_lo < alarm_hi", name="alarm_order"
        ),
        CheckConstraint(
            "(trip_lo IS NULL OR trip_hi IS NULL OR trip_lo < trip_hi)"
            " AND (trip_hi IS NULL OR alarm_hi IS NULL OR alarm_hi < trip_hi)"
            " AND (trip_lo IS NULL OR alarm_lo IS NULL OR trip_lo < alarm_lo)",
            name="trip_order",
        ),
        CheckConstraint(
            "(zone_ab IS NULL OR zone_bc IS NULL OR zone_ab < zone_bc)"
            " AND (zone_bc IS NULL OR zone_cd IS NULL OR zone_bc < zone_cd)"
            " AND (zone_ab IS NULL OR zone_cd IS NULL OR zone_ab < zone_cd)"
            " AND (zone_ab > 0) IS NOT FALSE AND (zone_bc > 0) IS NOT FALSE"
            " AND (zone_cd > 0) IS NOT FALSE",
            name="zone_order",
        ),
        Index("ix_tag_asset_id", "asset_id"),
    )

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    source: Mapped[str] = mapped_column(ForeignKey("gateway_source.code", ondelete="RESTRICT"))
    source_name: Mapped[str] = mapped_column(String(200))
    asset_id: Mapped[int] = mapped_column(ForeignKey("asset.id"))
    description: Mapped[str] = mapped_column(Text, default="")
    unit: Mapped[str] = mapped_column(String(50))
    range_lo: Mapped[float] = mapped_column(Float)
    range_hi: Mapped[float] = mapped_column(Float)
    interval_s: Mapped[int] = mapped_column(Integer)
    alarm_lo: Mapped[float | None] = mapped_column(Float, nullable=True)  # PHI-001 §5.3
    alarm_hi: Mapped[float | None] = mapped_column(Float, nullable=True)
    trip_lo: Mapped[float | None] = mapped_column(Float, nullable=True)
    trip_hi: Mapped[float | None] = mapped_column(Float, nullable=True)
    zone_ab: Mapped[float | None] = mapped_column(Float, nullable=True)
    zone_bc: Mapped[float | None] = mapped_column(Float, nullable=True)
    zone_cd: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class TagRoleMap(Base):
    """Which tag fills which role of its asset's type (FR-REG-04)."""

    __tablename__ = "tag_role_map"
    __table_args__ = (UniqueConstraint("asset_id", "type_role_id"), UniqueConstraint("tag_id"))

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    asset_id: Mapped[int] = mapped_column(ForeignKey("asset.id", ondelete="CASCADE"))
    type_role_id: Mapped[int] = mapped_column(ForeignKey("type_role.id", ondelete="RESTRICT"))
    tag_id: Mapped[int] = mapped_column(ForeignKey("tag.id", ondelete="CASCADE"))
