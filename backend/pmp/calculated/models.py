"""Tables of the calculated values (migrations 0053 and 0056)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from pmp.core import Base


class CalculatedValue(Base):
    """A tag whose samples are calculated from other tags with a library formula."""

    __tablename__ = "calculated_value"

    tag_id: Mapped[int] = mapped_column(ForeignKey("tag.id", ondelete="CASCADE"), primary_key=True)
    formula: Mapped[str] = mapped_column(String(40))
    constants: Mapped[dict[str, Any]] = mapped_column(JSONB)
    interval_s: Mapped[int] = mapped_column(Integer)  # the tag's, fixed: times are its multiples
    # Counts changes: what was calculated with an older set-up is not stored.
    revision: Mapped[int] = mapped_column(Integer, default=1)
    computed_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # live, included
    # How long after a time its value is calculated: the longest grace of the inputs' sources,
    # kept here by the scheduler so that ingestion can tell a late sample.
    grace_s: Mapped[int] = mapped_column(Integer, default=3)
    history_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # When the normal range of the inputs is learnt next. None: it is learnt.
    learn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    job_id: Mapped[int | None] = mapped_column(BigInteger)  # the last one that did its past
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[int | None] = mapped_column(Integer)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_by: Mapped[int | None] = mapped_column(Integer)


class CalculatedInput(Base):
    __tablename__ = "calculated_input"
    __table_args__ = (
        CheckConstraint("tag_id <> input_tag_id", name="calculated_input_other"),
        Index("calculated_input_used", "input_tag_id"),
    )

    tag_id: Mapped[int] = mapped_column(
        ForeignKey("calculated_value.tag_id", ondelete="CASCADE"), primary_key=True
    )
    key: Mapped[str] = mapped_column(String(40), primary_key=True)
    input_tag_id: Mapped[int] = mapped_column(ForeignKey("tag.id", ondelete="RESTRICT"))
    # As training statistics for a model's sensors: without them the rules take the instrument
    # range, on which a pressure at constant load looks flatlined.
    normal_range: Mapped[float | None] = mapped_column(Float)
    normal_std: Mapped[float | None] = mapped_column(Float)
    normal_scatter: Mapped[float | None] = mapped_column(Float)


class CalculatedTodo(Base):
    """A period of the past still to calculate, [from, until)."""

    __tablename__ = "calculated_todo"
    __table_args__ = (
        CheckConstraint("from_ts < until_ts", name="calculated_todo_order"),
        Index("calculated_todo_tag", "tag_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    tag_id: Mapped[int] = mapped_column(ForeignKey("calculated_value.tag_id", ondelete="CASCADE"))
    from_ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    until_ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))
