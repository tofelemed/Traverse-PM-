"""What people call the records of the audit trail: a code, a name or a number, not an ID."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from sqlalchemy.orm import Session

from pmp.cases import case_number
from pmp.core import AuditView, person_names
from pmp.diagnostics import list_modes
from pmp.modelling import list_model_heads, version_names
from pmp.registry import asset_codes, get_tags, list_roles

# The names of these records, by ID.
NAMED: Mapping[str, Callable[[Session, set[int]], dict[int, str]]] = {
    "alert": lambda _, ids: {i: f"A-{i}" for i in ids},
    "asset": asset_codes,
    "case": lambda _, ids: {i: case_number(i) for i in ids},
    "failure_mode": lambda s, _: {m.id: m.spec.name for m in list_modes(s, include_retired=True)},
    "model": lambda s, _: {m.id: f"{m.asset_code} / {m.name}" for m in list_model_heads(s)},
    "model_version": version_names,
    "tag": lambda s, ids: {t.id: t.source_name for t in get_tags(s, ids)},
    "user": person_names,
}
OF_TAG = ("calculated_value",)  # kept under the ID of its tag


def _entry(row: AuditView) -> dict[str, Any]:
    return {**(row.before or {}), **(row.after or {})}


def _subject(row: AuditView) -> tuple[str, int] | None:
    """The record whose name tells which one this is: itself, or what it belongs to."""
    kind, _, rest = row.entity_id.partition(":")
    if row.entity == "alert_rule" and kind.isdigit():  # "<model>:di"
        return "model", int(kind)
    if row.entity == "dq_rule" and kind in ("tag", "asset") and rest.isdigit():
        return kind, int(rest)
    if row.entity_id.isdigit():
        if row.entity in OF_TAG:
            return "tag", int(row.entity_id)
        if row.entity in NAMED:
            return row.entity, int(row.entity_id)
    entry = _entry(row)
    for of in ("tag", "asset", "model"):
        if isinstance(entry.get(f"{of}_id"), int):
            return of, entry[f"{of}_id"]
    return None


def record_names(session: Session, rows: Iterable[AuditView]) -> dict[int, str]:
    """By entry. A record that is gone is named by what the entry says of it, or its ID."""
    subjects = {row.id: (row, _subject(row)) for row in rows}
    wanted: dict[str, set[int]] = defaultdict(set)
    for _, subject in subjects.values():
        if subject is not None:
            wanted[subject[0]].add(subject[1])
    names = {kind: NAMED[kind](session, ids) for kind, ids in wanted.items()}
    roles = {}
    if any(row.entity == "type_role" for row, _ in subjects.values()):
        roles = {r.code: r.name for r in list_roles(session, include_retired=True)}
    found: dict[int, str] = {}
    for entry_id, (row, subject) in subjects.items():
        entry = _entry(row)
        said = next((entry[k] for k in ("source_name", "name", "code", "role") if entry.get(k)), "")
        known = names[subject[0]].get(subject[1]) if subject else None
        found[entry_id] = known or roles.get(said, str(said)) or row.entity_id
    return found
