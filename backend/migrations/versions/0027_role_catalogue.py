"""One plant-wide role catalogue with quantities and units of measure, and the ISO 14224
equipment class of an asset type (PHI-001 §5.2, §6).

Each equipment type kept its own roles (code, name and free-text unit), so one measurement
could get two codes and one code two meanings. The roles move into a catalogue: one row per
code, with the quantity it measures and a default unit from the units list; a type lists
the catalogue roles it uses.

A code that meant two quantities on different types (suction_flow as standard volume flow
on one and mass flow on another) is split: the quantity most types use keeps the code, the
other becomes <code>_<quantity>, and that type's failure modes, model templates and
role-scoped data-quality rules are moved to the new code. Units not in the units list keep
their text on tags and become "count" on roles; both are written to the log for review.
Tag units are rewritten to the list's canonical symbol (m3/h becomes m³/h).

Revision ID: 0027
Revises: 0026
"""

from __future__ import annotations

import json
import logging
import re
from collections import Counter, defaultdict
from typing import Any

import sqlalchemy as sa
from alembic import op

from pmp.registry.units import find_unit

revision: str = "0027"
down_revision: str | None = "0026"
branch_labels: str | None = None
depends_on: str | None = None

log = logging.getLogger("alembic.runtime.migration")
PLACEHOLDER = re.compile(r"\{([a-z0-9_]+)\}")


def _rename_in_template(definition: dict[str, Any], old: str, new: str) -> dict[str, Any]:
    for sensor in definition.get("sensors", []):
        if sensor.get("role") == old:
            sensor["role"] = new
    definition["mode_filters"] = [
        PLACEHOLDER.sub(lambda m: "{" + (new if m.group(1) == old else m.group(1)) + "}", f)
        for f in definition.get("mode_filters", [])
    ]
    for rule in (definition.get("alert_rules") or {}).get("sensors", []):
        if rule.get("role") == old:
            rule["role"] = new
    return definition


def upgrade() -> None:
    bind = op.get_bind()
    op.add_column("asset_type", sa.Column("iso_class", sa.String(8), nullable=True))
    op.create_table(
        "role",
        sa.Column("id", sa.Integer(), sa.Identity(), primary_key=True),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("quantity", sa.String(40), nullable=False),
        sa.Column("unit", sa.String(20), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("code", name="uq_role_code"),
    )
    op.add_column("type_role", sa.Column("role_id", sa.Integer(), nullable=True))

    rows = (
        bind.execute(
            sa.text(
                "SELECT tr.id, tr.asset_type_id, t.code AS type_code, tr.code, tr.name, tr.unit "
                "FROM type_role tr JOIN asset_type t ON t.id = tr.asset_type_id ORDER BY tr.id"
            )
        )
        .mappings()
        .all()
    )
    by_code: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        unit = find_unit(r["unit"] or "")
        if unit is None:
            log.warning(
                "Role %s on %s: unit %r is not in the units list; set to count, review it",
                r["code"],
                r["type_code"],
                r["unit"],
            )
        by_code[r["code"]].append({**r, "found": unit})

    taken = set(by_code)
    for code, group in by_code.items():
        quantities = Counter(g["found"].quantity if g["found"] else "dimensionless" for g in group)
        ordered = [q for q, _ in quantities.most_common()]
        for rank, quantity in enumerate(ordered):
            members = [
                g
                for g in group
                if (g["found"].quantity if g["found"] else "dimensionless") == quantity
            ]
            new_code = code
            if rank:
                new_code = f"{code}_{quantity}"
                while new_code in taken:
                    new_code += "_2"
                taken.add(new_code)
            name = Counter(m["name"] for m in members).most_common(1)[0][0]
            symbols = Counter(m["found"].symbol for m in members if m["found"])
            default_unit = symbols.most_common(1)[0][0] if symbols else "count"
            role_id = bind.execute(
                sa.text(
                    "INSERT INTO role (code, name, quantity, unit) "
                    "VALUES (:code, :name, :quantity, :unit) RETURNING id"
                ),
                {"code": new_code, "name": name, "quantity": quantity, "unit": default_unit},
            ).scalar_one()
            for m in members:
                bind.execute(
                    sa.text("UPDATE type_role SET role_id = :role WHERE id = :id"),
                    {"role": role_id, "id": m["id"]},
                )
                if new_code != code:
                    _move_references(bind, m["asset_type_id"], m["type_code"], code, new_code)

    op.alter_column("type_role", "role_id", nullable=False)
    op.drop_constraint("uq_type_role_asset_type_id_code", "type_role", type_="unique")
    op.create_unique_constraint(
        "uq_type_role_asset_type_id_role_id", "type_role", ["asset_type_id", "role_id"]
    )
    op.create_foreign_key(
        "fk_type_role_role_id_role", "type_role", "role", ["role_id"], ["id"], ondelete="RESTRICT"
    )
    op.drop_column("type_role", "code")
    op.drop_column("type_role", "name")
    op.drop_column("type_role", "unit")

    for tag_id, name, text in bind.execute(sa.text("SELECT id, source_name, unit FROM tag")).all():
        unit = find_unit(text or "")
        if unit is None:
            log.warning("Tag %s: unit %r is not in the units list; review it", name, text)
        elif unit.symbol != text:
            bind.execute(
                sa.text("UPDATE tag SET unit = :unit WHERE id = :id"),
                {"unit": unit.symbol, "id": tag_id},
            )


def _move_references(
    bind: sa.engine.Connection, type_id: int, type_code: str, old: str, new: str
) -> None:
    log.warning(
        "Role %s on %s measures a different quantity than elsewhere: renamed %s",
        old,
        type_code,
        new,
    )
    versions = bind.execute(
        sa.text(
            "SELECT v.id, v.symptoms FROM failure_mode_version v "
            "JOIN failure_mode m ON m.id = v.failure_mode_id WHERE m.asset_type_id = :type"
        ),
        {"type": type_id},
    ).all()
    for version_id, symptoms in versions:
        changed = [{**s, "role": new} if s.get("role") == old else s for s in symptoms or []]
        if changed != symptoms:
            bind.execute(
                sa.text(
                    "UPDATE failure_mode_version SET symptoms = CAST(:s AS jsonb) WHERE id = :id"
                ),
                {"s": json.dumps(changed), "id": version_id},
            )
    for template_id, definition in bind.execute(
        sa.text("SELECT id, definition FROM model_template WHERE asset_type_id = :type"),
        {"type": type_id},
    ).all():
        updated = _rename_in_template(json.loads(json.dumps(definition)), old, new)
        if updated != definition:
            bind.execute(
                sa.text("UPDATE model_template SET definition = CAST(:d AS jsonb) WHERE id = :id"),
                {"d": json.dumps(updated), "id": template_id},
            )
    bind.execute(
        sa.text("UPDATE dq_rule SET scope_key = :new WHERE scope = 'role' AND scope_key = :old"),
        {"new": f"{type_code}/{new}", "old": f"{type_code}/{old}"},
    )


def downgrade() -> None:
    op.add_column("type_role", sa.Column("code", sa.String(64), nullable=True))
    op.add_column("type_role", sa.Column("name", sa.String(200), nullable=True))
    op.add_column("type_role", sa.Column("unit", sa.String(50), nullable=True, server_default=""))
    op.execute(
        "UPDATE type_role tr SET code = r.code, name = r.name, unit = r.unit "
        "FROM role r WHERE r.id = tr.role_id"
    )
    op.alter_column("type_role", "code", nullable=False)
    op.alter_column("type_role", "name", nullable=False)
    op.alter_column("type_role", "unit", nullable=False)
    op.drop_constraint("fk_type_role_role_id_role", "type_role", type_="foreignkey")
    op.drop_constraint("uq_type_role_asset_type_id_role_id", "type_role", type_="unique")
    op.create_unique_constraint(
        "uq_type_role_asset_type_id_code", "type_role", ["asset_type_id", "code"]
    )
    op.drop_column("type_role", "role_id")
    op.drop_table("role")
    op.drop_column("asset_type", "iso_class")
