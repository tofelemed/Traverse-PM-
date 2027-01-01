"""Plant-wide settings the administrator chooses on screen.

The plant time zone: times are stored and sent in UTC and shown in this zone, with the zone
named in the time-range control (PDS §3.3); quiet hours and the daily digest follow it too.
Until an administrator chooses one, the zone configured for the installation
(PMP_PLANT_TIMEZONE) applies.

The currency: the value of a finding is kept as a plain number and read in this currency.
"""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

from sqlalchemy import CheckConstraint, DateTime, Integer, String, func
from sqlalchemy.orm import Mapped, Session, mapped_column

from pmp.core.access import Permission, authorize
from pmp.core.audit import Actor, audit_change
from pmp.core.db import Base

_default_zone = "Asia/Dubai"  # the configured default (PMP_PLANT_TIMEZONE)


class PlantSettingRow(Base):
    __tablename__ = "plant_setting"
    __table_args__ = (CheckConstraint("id = 1", name="one_row"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    time_zone: Mapped[str | None] = mapped_column(String(64))  # None: the configured one
    currency: Mapped[str | None] = mapped_column(String(3))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PlantSettingError(ValueError):
    """A plant setting that is not allowed."""


def configure_default_zone(zone: str) -> None:
    """The installation's configured zone, used until an administrator chooses one."""
    global _default_zone
    _default_zone = _checked(zone)


def _checked(zone: str) -> str:
    zone = zone.strip()
    if zone not in available_timezones():
        raise PlantSettingError(f"{zone!r} is not a time zone (use an IANA name like Asia/Dubai)")
    try:
        ZoneInfo(zone)
    except (ZoneInfoNotFoundError, ValueError):
        raise PlantSettingError(f"{zone!r} is not a time zone") from None
    return zone


def plant_time_zone(session: Session) -> str:
    """The zone the plant's times are shown in."""
    row = session.get(PlantSettingRow, 1)
    return row.time_zone if row is not None and row.time_zone else _default_zone


def plant_zone(session: Session) -> ZoneInfo:
    return ZoneInfo(plant_time_zone(session))


def plant_day(session: Session, now: datetime) -> date:
    """The date at the plant: what is overdue follows it, not the date in UTC."""
    return now.astimezone(plant_zone(session)).date()


def set_plant_time_zone(session: Session, actor: Actor, zone: str) -> str:
    """Administrators only; audited."""
    authorize(actor, Permission.ADMINISTRATION, what="plant settings")
    zone = _checked(zone)
    before = plant_time_zone(session)
    if zone == before:
        return zone
    row = session.get(PlantSettingRow, 1, with_for_update=True)
    if row is None:
        session.add(PlantSettingRow(id=1, time_zone=zone))
    else:
        row.time_zone = zone
        row.updated_at = func.now()
    session.flush()
    audit_change(
        session,
        actor,
        entity="plant_setting",
        entity_id=1,
        action="update",
        before={"time_zone": before},
        after={"time_zone": zone},
    )
    return zone


def plant_currency(session: Session) -> str | None:
    """The currency of the values of findings, such as AED; None until one is chosen."""
    row = session.get(PlantSettingRow, 1)
    return row.currency if row is not None else None


def set_plant_currency(session: Session, actor: Actor, currency: str) -> str:
    """Administrators only; audited. Values already entered are not converted."""
    authorize(actor, Permission.ADMINISTRATION, what="plant settings")
    code = currency.strip().upper()
    if not (len(code) == 3 and code.isascii() and code.isalpha()):
        raise PlantSettingError("Give the three letters of the currency, such as AED or EUR")
    before = plant_currency(session)
    if code == before:
        return code
    row = session.get(PlantSettingRow, 1, with_for_update=True)
    if row is None:
        session.add(PlantSettingRow(id=1, currency=code))
    else:
        row.currency = code
        row.updated_at = func.now()
    session.flush()
    audit_change(
        session,
        actor,
        entity="plant_setting",
        entity_id=1,
        action="update",
        before={"currency": before},
        after={"currency": code},
    )
    return code
