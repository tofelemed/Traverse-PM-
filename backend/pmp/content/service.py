"""Standard content: the failure modes and model templates a release ships (ADR-0002).

Every customer gets the same standard content and may change its copy. A release never
changes that copy by itself, because diagnostics and new models would change with it
(management of change): it offers what is new, and a model engineer takes it over or keeps
the plant's own version. Only a new installation, with no failure mode and no template yet,
is filled at once.

For each item PMP keeps the standard version last decided on. The plant's copy is unchanged
if it still equals that version, and nothing is offered again until the standard changes.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from functools import cache
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

import pmp
from pmp.content.models import StandardContent
from pmp.core import Actor, Permission, audit_change, authorize
from pmp.diagnostics import (
    list_modes,
    mode_from_dict,
    mode_to_dict,
    save_mode,
    task_from,
    task_to_dict,
)
from pmp.modelling import list_templates, save_template

MODES_FILE = Path(__file__).parent / "failure_modes.json"
TEMPLATES_FILE = Path(__file__).parent / "templates.json"


class ContentError(ValueError):
    """The request names an item that is not in the standard content."""


class Kind(StrEnum):
    FAILURE_MODE = "failure_mode"
    TEMPLATE = "template"


class State(StrEnum):
    NEW = "new"  # the plant does not have it
    UPDATE = "update"  # the standard changed; the plant did not change its copy
    CHANGED = "changed"  # the standard changed, or was never compared, and the plant differs
    OWN = "own"  # the plant keeps its own version, or does without
    CURRENT = "current"  # the plant has the standard


TO_DECIDE = frozenset({State.NEW, State.UPDATE, State.CHANGED})


@dataclass(frozen=True, order=True)
class ItemKey:
    kind: Kind
    asset_type: str
    code: str


@dataclass(frozen=True)
class StandardItem:
    key: ItemKey
    name: str
    state: State
    standard: dict[str, Any]
    plant: dict[str, Any] | None  # None: not there, or retired


@cache
def standard_content() -> Mapping[ItemKey, dict[str, Any]]:
    """What this release ships, in the form the plant's own content is compared in."""
    found: dict[ItemKey, dict[str, Any]] = {}
    for raw in _read(MODES_FILE)["modes"]:
        found[ItemKey(Kind.FAILURE_MODE, raw["asset_type"], raw["code"])] = _mode(raw)
    for raw in _read(TEMPLATES_FILE)["templates"]:
        found[ItemKey(Kind.TEMPLATE, raw["asset_type"], raw["name"])] = {
            "model_name": raw["model_name"],
            "description": raw["description"],
            "definition": {
                k: v
                for k, v in raw.items()
                if k not in ("asset_type", "name", "model_name", "description")
            },
        }
    return found


def _read(file: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(file.read_text(encoding="utf-8"))
    return data


def _mode(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Tasks in one form, so that a plant's tasks kept as texts are the same tasks."""
    content = {k: v for k, v in raw.items() if k not in ("asset_type", "code")}
    return {**content, "tasks": [task_to_dict(task_from(t)) for t in raw.get("tasks", [])]}


def _plant_content(session: Session) -> dict[ItemKey, dict[str, Any]]:
    found = {
        ItemKey(Kind.FAILURE_MODE, m.asset_type, m.spec.code): _mode(mode_to_dict(m))
        for m in list_modes(session)
    }
    for t in list_templates(session):
        found[ItemKey(Kind.TEMPLATE, t.asset_type, t.name)] = {
            "model_name": t.model_name,
            "description": t.description,
            "definition": t.definition,
        }
    return found


def _decided(session: Session) -> dict[ItemKey, dict[str, Any]]:
    """The standard that the plant last took over or decided against, per item."""
    rows = session.scalars(select(StandardContent)).all()
    return {
        ItemKey(Kind(r.kind), r.asset_type, r.code): (
            _mode(r.content) if r.kind == Kind.FAILURE_MODE else r.content
        )
        for r in rows
    }


def _state(
    standard: dict[str, Any], plant: dict[str, Any] | None, decided: dict[str, Any] | None
) -> State:
    if plant == standard:
        return State.CURRENT
    if decided == standard:
        return State.OWN
    if plant is None and decided is None:
        return State.NEW
    return State.UPDATE if plant is not None and plant == decided else State.CHANGED


def list_standard(session: Session) -> list[StandardItem]:
    """Each item of this release's standard content, compared with the plant's."""
    plant, decided = _plant_content(session), _decided(session)
    retired = {
        ItemKey(Kind.FAILURE_MODE, m.asset_type, m.spec.code)
        for m in list_modes(session, include_retired=True)
        if m.retired_at is not None
    }
    items = []
    for key, standard in standard_content().items():
        state = _state(standard, plant.get(key), decided.get(key))
        if state is State.NEW and key in retired:
            state = State.CHANGED  # the plant took it out: not something it never saw
        name = str(standard.get("name", key.code))
        items.append(StandardItem(key, name, state, standard, plant.get(key)))
    return sorted(items, key=lambda i: i.key)


def _decide(session: Session, actor: Actor, key: ItemKey) -> None:
    row = session.get(StandardContent, (key.kind.value, key.asset_type, key.code))
    if row is None:
        row = StandardContent(kind=key.kind.value, asset_type=key.asset_type, code=key.code)
        session.add(row)
    row.content = standard_content()[key]
    row.release = pmp.__version__
    row.decided_by = actor.user_id


def _require(keys: Iterable[ItemKey]) -> list[ItemKey]:
    chosen = list(dict.fromkeys(keys))
    unknown = [k for k in chosen if k not in standard_content()]
    if unknown:
        names = ", ".join(f"{k.kind.value} {k.asset_type}/{k.code}" for k in unknown)
        raise ContentError(f"Not in the standard content: {names}")
    return chosen


def take_over(session: Session, actor: Actor, keys: Iterable[ItemKey]) -> None:
    """Make the plant's copy of these items the standard one. A failure mode gets a new
    version; a template is replaced. Models built from a template stay as they are."""
    for key in _require(keys):
        content = standard_content()[key]
        if key.kind is Kind.FAILURE_MODE:
            asset_type, spec = mode_from_dict(
                {"asset_type": key.asset_type, "code": key.code, **content}
            )
            save_mode(session, actor, asset_type, spec, f"Standard of release {pmp.__version__}")
        else:
            save_template(
                session,
                actor,
                key.asset_type,
                key.code,
                content["definition"],
                model_name=content["model_name"],
                description=content["description"],
            )
        _decide(session, actor, key)
    session.flush()


def keep_own(session: Session, actor: Actor, keys: Iterable[ItemKey]) -> None:
    """Leave the plant's version, and ask again only when the standard changes."""
    chosen = _require(keys)
    for permission in {
        Permission.FAILURE_MODES if k.kind is Kind.FAILURE_MODE else Permission.MODELS
        for k in chosen
    }:
        authorize(actor, permission, None, what="the standard content")
    for key in chosen:
        _decide(session, actor, key)
        audit_change(
            session,
            actor,
            entity="standard_content",
            entity_id=f"{key.kind.value}/{key.asset_type}/{key.code}",
            action="keep_own",
            after={"release": pmp.__version__},
        )
    session.flush()


def prepare_content(session: Session) -> list[StandardItem]:
    """After the migrations: fill a new installation, and note which items it has as they
    are shipped, so that a later change shows as an update. Returns what is to be decided."""
    actor = Actor.system()
    decided = _decided(session)
    has_content = list_modes(session, include_retired=True) or list_templates(session)
    if not decided and not has_content:
        take_over(session, actor, standard_content())
    for item in list_standard(session):
        if item.state is State.CURRENT and (decided.get(item.key) != item.standard):
            _decide(session, actor, item.key)
    session.flush()
    return [i for i in list_standard(session) if i.state in TO_DECIDE]
