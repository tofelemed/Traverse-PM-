"""Tables of control loops and instruments (migration 0041). Internal to pmp.loops."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from pmp.core import Base, RetainedRecords

LOOP_RESULT_RECORDS = RetainedRecords("loops", "loop_result", "window_end")
INSTRUMENT_CONDITION_RECORDS = RetainedRecords("loops", "instrument_condition", "ended_at")


class LoopResultRow(Base):
    """The result shown for a window: the recalculated one if there is one."""

    __tablename__ = "loop_result"

    site: Mapped[str] = mapped_column(String(128), primary_key=True)
    loop_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    window_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    recalculated: Mapped[bool] = mapped_column(Boolean)
    diagnosis: Mapped[str] = mapped_column(String(100))
    severity: Mapped[str] = mapped_column(String(20))
    confidence: Mapped[float] = mapped_column(Float)
    grade: Mapped[str] = mapped_column(String(20))
    control_mode: Mapped[str | None] = mapped_column(String(10))
    # The valve's own hypothesis: `diagnosis` names only the cause with the highest score.
    stiction_state: Mapped[str | None] = mapped_column(String(20))
    stiction_score: Mapped[float | None] = mapped_column(Float)
    recommendation: Mapped[str] = mapped_column(Text)
    valve_id: Mapped[str | None] = mapped_column(String(128))
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB)  # the figures shown
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class InstrumentRow(Base):
    """The newest state of an instrument."""

    __tablename__ = "instrument_state"

    site: Mapped[str] = mapped_column(String(128), primary_key=True)
    device_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    tag_name: Mapped[str | None] = mapped_column(String(200))
    source_id: Mapped[str] = mapped_column(String(128))
    producer_id: Mapped[str] = mapped_column(String(128))
    producer_epoch: Mapped[int] = mapped_column(BigInteger)
    sequence: Mapped[int] = mapped_column(BigInteger)
    flags: Mapped[list[str]] = mapped_column(ARRAY(String(1)))  # the last known
    complete: Mapped[bool] = mapped_column(Boolean)
    collection_state: Mapped[str] = mapped_column(String(20))
    measurement_impact: Mapped[str] = mapped_column(String(20))
    native_status: Mapped[str] = mapped_column(Text)
    loop_links: Mapped[list[dict[str, str]]] = mapped_column(JSONB)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # The application reports only changes: its last report holds until the next one.
    changes_only: Mapped[bool] = mapped_column(Boolean, default=False)
    scan_interval_s: Mapped[float | None] = mapped_column(Float)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ConditionRow(Base):
    """One occurrence of a diagnostic, from its start to its end."""

    __tablename__ = "instrument_condition"

    site: Mapped[str] = mapped_column(String(128), primary_key=True)
    device_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    diagnostic_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    source: Mapped[str] = mapped_column(String(128), default="")
    flags: Mapped[list[str]] = mapped_column(ARRAY(String(1)))  # none: only its end is known
    code: Mapped[str] = mapped_column(String(64))
    message: Mapped[str] = mapped_column(Text)
    cause: Mapped[str] = mapped_column(Text)
    remedy: Mapped[str] = mapped_column(Text)
    measurement_impact: Mapped[str] = mapped_column(String(20))
    severity: Mapped[int | None] = mapped_column(Integer)
    confidence_pct: Mapped[float | None] = mapped_column(Float)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    close_reason: Mapped[str] = mapped_column(String(40))


class SourceRow(Base):
    """Whether a diagnostic system is there to report."""

    __tablename__ = "instrument_source"

    site: Mapped[str] = mapped_column(String(128), primary_key=True)
    source_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    state: Mapped[str] = mapped_column(String(20))
    since: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    producer_epoch: Mapped[int] = mapped_column(BigInteger)
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class LinkRow(Base):
    """An equipment's control loop, or an instrument that belongs to no loop."""

    __tablename__ = "asset_loop_link"

    asset_id: Mapped[int] = mapped_column(
        ForeignKey("asset.id", ondelete="CASCADE"), primary_key=True
    )
    kind: Mapped[str] = mapped_column(String(12), primary_key=True)  # loop, instrument
    site: Mapped[str] = mapped_column(String(128), primary_key=True)
    ref: Mapped[str] = mapped_column(String(128), primary_key=True)
