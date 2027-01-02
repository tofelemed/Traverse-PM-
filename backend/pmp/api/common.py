"""Shared API pieces (ARC §7.3): cursor pages, UTC times, scope filtering.

- Lists are paged with opaque cursors: pass `next_cursor` back as `cursor` for the next
  page. A cursor encodes the sort key of the last item, so pages stay stable while rows
  are added.
- Times are ISO 8601 with a time zone; a time without one is refused (400) rather than
  guessed.
- A user scoped to part of the hierarchy sees only that part: lists leave out what is
  outside, and a single item outside is "not found" (404), so its existence is not
  revealed.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Generic, TypeVar, overload

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from pmp.api.deps import SignedIn
from pmp.api.problems import ProblemError
from pmp.core import EARLIEST, Permission, plant_zone
from pmp.diagnostics import WorkDetails
from pmp.registry import AssetView, RegistryError, find_asset, get_asset_by_id

ItemT = TypeVar("ItemT")
MAX_LIMIT = 1000
LATEST = datetime(9999, 1, 1, tzinfo=UTC)


class Page(BaseModel, Generic[ItemT]):  # noqa: UP046  (pydantic generic model)
    items: list[ItemT]
    next_cursor: str | None = Field(
        default=None, description="Pass as `cursor` for the next page; null on the last page"
    )


def encode_cursor(key: Any) -> str:
    return base64.urlsafe_b64encode(json.dumps(key, default=str).encode()).decode().rstrip("=")


def decode_cursor(cursor: str) -> Any:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        return json.loads(base64.urlsafe_b64decode(padded.encode()))
    except (ValueError, json.JSONDecodeError):
        raise bad_cursor() from None


def page[T](
    items: Sequence[T], key: Callable[[T], Any], cursor: str | None, limit: int
) -> tuple[list[T], str | None]:
    """One page of `items` (already sorted by `key`) after `cursor`."""
    start = 0
    if cursor is not None:
        after = decode_cursor(cursor)
        start = next((i for i, item in enumerate(items) if _gt(key(item), after)), len(items))
    chunk = list(items[start : start + limit])
    more = start + limit < len(items)
    return chunk, (encode_cursor(key(chunk[-1])) if more and chunk else None)


def after_id(cursor: str | None) -> int:
    """Where the next page of a list in order of ID begins: after this ID."""
    if cursor is None:
        return 0
    key = decode_cursor(cursor)
    if not isinstance(key, int) or isinstance(key, bool):
        raise bad_cursor()
    return key


def bad_cursor() -> ProblemError:
    return ProblemError(400, "invalid_cursor", "Invalid cursor", "Use next_cursor as given.")


def _gt(a: Any, b: Any) -> bool:
    return bool(json.loads(json.dumps(a, default=str)) > b)


@overload
def utc(value: datetime, name: str) -> datetime: ...
@overload
def utc(value: datetime | None, name: str) -> datetime | None: ...
def utc(value: datetime | None, name: str) -> datetime | None:
    """A time that is looked from or to. Nothing is stored outside the years below, so a time
    beyond them means the beginning or the end, and no step is counted past the calendar."""
    if value is None:
        return None
    if value.tzinfo is None:
        raise ProblemError(
            400,
            "invalid_time",
            f"{name} needs a time zone",
            "Use ISO 8601, e.g. 2026-10-21T08:00Z.",
        )
    return min(max(value, EARLIEST), LATEST)


def can_see(user: SignedIn, asset_path: str | None) -> bool:
    return user.session.principal.grant(Permission.VIEW, asset_path)


def visible_scopes(user: SignedIn) -> list[int] | None:
    """`can_see` for a query: the assets at the top of what the user may see; None: all."""
    return user.session.principal.visible_scopes()


def visible_asset(session: Session, user: SignedIn, asset_id: int) -> AssetView:
    """The asset of a request; one outside the user's part of the plant does not exist."""
    try:
        asset = get_asset_by_id(session, asset_id)
    except RegistryError:
        raise not_found("Asset") from None
    if not can_see(user, asset.path):
        raise not_found("Asset")
    return asset


def asset_for(session: Session, user: SignedIn | None, code: str) -> AssetView:
    """The asset a list is narrowed to (no user: an API key, for the whole plant).

    One outside the user's part of the plant answers as one that does not exist; those above
    it, such as the site, may be named."""
    asset = find_asset(session, code)
    if asset is not None:
        if user is None or can_see(user, asset.path):
            return asset
        for scope in visible_scopes(user) or ():
            if str(asset.id) in get_asset_by_id(session, scope).path.split("."):
                return asset
    raise not_found("Asset")


def not_found(what: str) -> ProblemError:
    return ProblemError(404, "not_found", f"{what} not found")


def changed_meanwhile(changes: Mapping[str, str | None]) -> ProblemError:
    """The refusal (409) of a change that began from values someone else has changed since:
    what was changed, and to what (None: not said)."""
    said = [
        f"{what} was changed meanwhile{'' if now is None else f', to: {now}'}."
        for what, now in changes.items()
    ]
    return ProblemError(
        409,
        "changed_meanwhile",
        "Changed meanwhile",
        f"{' '.join(said)} Save again to replace {'it' if len(said) == 1 else 'them'}.",
    )


def refuse_changed_since(
    session: Session,
    seen: BaseModel | None,
    current: Mapping[str, object],
    names: Mapping[str, str],
) -> None:
    """`seen` has the values the person saw when they began; one that someone else has changed
    since is not replaced without notice. A client that sends none is not checked."""
    begun = seen.model_dump(exclude_unset=True) if seen else {}
    changes = {
        names[field]: _shown(session, current[field])
        for field, value in begun.items()
        if current[field] != value
    }
    if changes:
        raise changed_meanwhile(changes)


def _shown(session: Session, value: object) -> str | None:
    if value is None or value == "":
        return "removed"
    if isinstance(value, list):
        return None  # too long for a sentence
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, datetime):
        local = value.astimezone(plant_zone(session))
        return f"{local.day} {local:%b %Y %H:%M}"
    return f"{value:g}" if isinstance(value, float) else str(getattr(value, "label", value))


MAX_CHANGES = 12


def _short(value: Any) -> str:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = value if isinstance(value, str) else repr(value)
    return text if len(text) <= 40 else text[:39] + "…"


def differences(before: Any, after: Any, at: str = "") -> list[str]:
    """What differs between two JSON values, one line per field: 'field: before → after'."""
    if isinstance(before, dict) and isinstance(after, dict):
        lines: list[str] = []
        for key in sorted(set(before) | set(after), key=str):
            where = f"{at}.{key}" if at else str(key)
            if key not in before:
                lines.append(f"{where}: added {_short(after[key])}")
            elif key not in after:
                lines.append(f"{where}: removed")
            else:
                lines.extend(differences(before[key], after[key], where))
        return lines
    if before == after:
        return []
    if isinstance(before, list) and isinstance(after, list):
        return [f"{at}: {len(before)} → {len(after)} entries, changed"]
    return [f"{at}: {_short(before)} → {_short(after)}"]


def trimmed(lines: list[str]) -> list[str]:
    if len(lines) <= MAX_CHANGES:
        return lines
    return [*lines[: MAX_CHANGES - 1], f"and {len(lines) - MAX_CHANGES + 1} more"]


class WorkDetailsBody(BaseModel):
    """Who does a task, and what it takes; null where it is not known."""

    by: str | None = Field(default=None, description="Operator, Maintenance or Engineering")
    needs: str | None = Field(
        default=None, description="what the equipment must be: Running, Stopped or Either"
    )
    parts: str | None = Field(default=None, description="parts needed, in a few words")
    hours: float | None = Field(default=None, description="working hours, above 0")


def details_body(details: WorkDetails) -> dict[str, Any]:
    return {
        "by": details.by,
        "needs": details.needs,
        "parts": details.parts or None,
        "hours": details.hours,
    }
