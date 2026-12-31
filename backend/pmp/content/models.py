"""Standard content tables (migration 0040): standard_content.

Internal to the content module. Other modules use pmp.content's public interface.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Integer, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from pmp.core import Base


class StandardContent(Base):
    """The last version of an item this installation decided on, taken over or not."""

    __tablename__ = "standard_content"

    kind: Mapped[str] = mapped_column(String(16), primary_key=True)
    asset_type: Mapped[str] = mapped_column(String(64), primary_key=True)
    code: Mapped[str] = mapped_column(String(64), primary_key=True)
    content: Mapped[dict[str, Any]] = mapped_column(JSONB)
    release: Mapped[str] = mapped_column(String(32))
    decided_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    decided_by: Mapped[int | None] = mapped_column(Integer)
