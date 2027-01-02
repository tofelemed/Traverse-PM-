"""Hierarchy and tag import from CSV or Excel (UC-03, FR-REG-03).

Validate first, then commit atomically: the whole file is parsed and checked, every
problem is reported with its sheet, line and column, and nothing is written unless the
file is completely valid. Re-importing the same file changes nothing (idempotent).

For a record that already exists, a blank optional cell, or an optional column left out,
keeps the stored value; "-" clears it. The report lists every field the import changes.

Sheets (Excel) or files (CSV, named after the sheet):
    sources      code, name, description
    assets       code, name, level, parent, criticality, asset_type, description, safety,
                 environment, production, repair_cost (High, Medium, Low), spare (yes, no),
                 criticality_reason
    tags         source, source_name, asset, description, unit, range_lo, range_hi,
                 interval_s, alarm_lo, alarm_hi, trip_lo, trip_hi, zone_ab, zone_bc,
                 zone_cd, role

Equipment types and roles come from the equipment library (G14): an asset names a library
type and a tag a role of it. A file with an asset_types, roles or role_catalogue sheet is
refused, since a file cannot add to the library.
"""

from __future__ import annotations

import csv
import io
import zipfile
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from functools import partial
from itertools import islice
from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from pmp.core import Actor, Permission, authorize
from pmp.registry.domain import (
    CONSEQUENCES,
    AssetLevel,
    Consequence,
    Criticality,
    CriticalityBasis,
    RegistryError,
    TagSpec,
    check_code,
    check_criticality,
    check_criticality_reason,
    check_description,
    check_name,
    check_parent_level,
)
from pmp.registry.models import (
    Asset,
    AssetType,
    GatewaySource,
    Role,
    Tag,
    TagRoleMap,
    TypeRole,
)
from pmp.registry.service import (
    AssetSpec,
    Change,
    register_source,
    source_key,
    upsert_asset,
    upsert_tag,
)
from pmp.registry.units import find_unit, measures, takes_zones

SHEETS: dict[str, tuple[set[str], set[str]]] = {
    # sheet: (required columns, optional columns)
    "sources": ({"code", "name"}, {"description"}),
    "assets": (
        {"code", "name", "level"},
        {"parent", "criticality", "asset_type", "description", *CONSEQUENCES, "spare"}
        | {"criticality_reason"},
    ),
    "tags": (
        {"source", "source_name", "asset", "unit", "range_lo", "range_hi", "interval_s"},
        {
            "description",
            "alarm_lo",
            "alarm_hi",
            "trip_lo",
            "trip_hi",
            "zone_ab",
            "zone_bc",
            "zone_cd",
            "role",
        },
    ),
}
# Equipment types and roles come from the equipment library (G14); a file cannot add them.
LIBRARY_SHEETS = ("role_catalogue", "asset_types", "roles")
ZONES = ("zone_ab", "zone_bc", "zone_cd")
MAX_ROWS = 100_000
MAX_IMPORT_BYTES = 20 * 1024 * 1024  # all files of one import together
MAX_UNPACKED_BYTES = 200 * 1024 * 1024  # a workbook is a ZIP archive: what it may unpack to
CLEAR = "-"  # in an optional cell: clear the stored value


@dataclass(frozen=True)
class Row:
    sheet: str
    line: int  # line number as the user sees it (header is line 1)
    values: Mapping[str, str]

    def get(self, column: str) -> str:
        return self.values.get(column, "").strip()


@dataclass(frozen=True)
class Problem:
    sheet: str
    line: int
    column: str
    message: str

    def __str__(self) -> str:
        where = f"{self.sheet}, line {self.line}" if self.line else self.sheet
        if self.column:
            where += f", column {self.column}"
        return f"{where}: {self.message}"


@dataclass(frozen=True)
class FieldChange:
    """One stored field the import changes."""

    sheet: str
    line: int
    item: str  # the record's key as the file gives it
    column: str
    before: str
    after: str

    def __str__(self) -> str:
        return (
            f"{self.sheet}, line {self.line}, {self.item}: {self.column} "
            f"{self.before or '(blank)'} \u2192 {self.after or '(blank)'}"
        )


@dataclass
class ImportReport:
    problems: list[Problem] = field(default_factory=list)
    counts: dict[str, Counter[str]] = field(default_factory=dict)
    changes: list[FieldChange] = field(default_factory=list)
    committed: bool = False

    @property
    def ok(self) -> bool:
        return not self.problems

    def count(self, sheet: str, change: Change) -> None:
        self.counts.setdefault(sheet, Counter())[change.value] += 1

    def summary(self) -> str:
        if self.problems:
            lines = [f"Import rejected: {len(self.problems)} problem(s); nothing was changed."]
            lines += [f"  {p}" for p in self.problems]
            return "\n".join(lines)
        lines = ["Import committed." if self.committed else "Import is valid (dry run)."]
        for sheet in SHEETS:
            if sheet in self.counts:
                c = self.counts[sheet]
                lines.append(
                    f"  {sheet}: {c['created']} created, {c['updated']} updated, "
                    f"{c['unchanged']} unchanged"
                )
        if self.changes:
            lines.append(f"  {len(self.changes)} field change(s) on existing records:")
            lines += [f"    {c}" for c in self.changes]
        return "\n".join(lines)


# ------------------------------------------------------------------ reading files


def _normalise_header(cell: object) -> str:
    return str(cell or "").strip().lower().replace(" ", "_")


def _cell_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _rows_from_table(
    sheet: str, header: list[object], body: Iterable[Iterable[object]]
) -> list[Row]:
    columns = [_normalise_header(h) for h in header]
    rows: list[Row] = []
    for offset, raw in enumerate(body, start=2):
        cells = [_cell_text(v) for v in raw]
        if not any(c.strip() for c in cells):
            continue  # skip blank lines
        values = {col: cells[i] if i < len(cells) else "" for i, col in enumerate(columns) if col}
        rows.append(Row(sheet, offset, values))
    return rows


class _UnreadableError(ValueError):
    """A file that cannot be read as what its name says."""


def read_csv(sheet: str, data: bytes) -> list[Row]:
    try:
        text = data.decode("utf-8-sig")  # Excel adds a byte-order mark
    except UnicodeDecodeError as error:
        line = data.count(b"\n", 0, error.start) + 1
        raise _UnreadableError(
            f"not UTF-8 text (first problem on line {line}); in Excel, save it as "
            "'CSV UTF-8 (Comma delimited)'"
        ) from None
    try:
        dialect: Any = csv.Sniffer().sniff(text.splitlines()[0] if text else ",", ",;\t")
    except csv.Error:
        dialect = csv.excel
    # One row over the limit is enough to refuse the file (`_check_columns`).
    try:
        table = list(islice(csv.reader(io.StringIO(text), dialect), MAX_ROWS + 2))
    except csv.Error as error:
        raise _UnreadableError(f"not a valid CSV file: {error}") from None
    if not table:
        return []
    return _rows_from_table(sheet, list(table[0]), table[1:])


def _check_archive(data: bytes) -> None:
    """Refuse a workbook that unpacks to far more than any registry needs."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        unpacked = sum(entry.file_size for entry in archive.infolist())
    if unpacked > MAX_UNPACKED_BYTES:
        raise _UnreadableError(f"unpacks to more than {MAX_UNPACKED_BYTES // 1024**2} MB")


def read_workbook(data: bytes) -> dict[str, list[Row]]:
    try:
        _check_archive(data)
        return _read_workbook(data)
    except _UnreadableError:
        raise
    except Exception:  # openpyxl raises many kinds for a damaged or renamed file
        raise _UnreadableError("not a readable Excel workbook (.xlsx)") from None


def _read_workbook(data: bytes) -> dict[str, list[Row]]:
    workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    sheets: dict[str, list[Row]] = {}
    for worksheet in workbook.worksheets:
        name = _normalise_header(worksheet.title)
        if name not in SHEETS and name not in LIBRARY_SHEETS:
            continue
        table = list(islice(worksheet.iter_rows(values_only=True), MAX_ROWS + 2))
        if table:
            sheets[name] = _rows_from_table(name, list(table[0]), table[1:])
    workbook.close()
    return sheets


def read_files(paths: Iterable[Path]) -> tuple[dict[str, list[Row]], list[Problem]]:
    """Read .xlsx workbooks and/or .csv files named after their sheet (e.g. assets.csv)."""
    sheets: dict[str, list[Row]] = {}
    problems: list[Problem] = []
    files = list(paths)
    if sum(path.stat().st_size for path in files) > MAX_IMPORT_BYTES:
        limit = f"the files are larger than {MAX_IMPORT_BYTES // 1024**2} MB together"
        return {}, [Problem("files", 0, "", limit)]
    for path in files:
        try:
            _read_file(path, sheets, problems)
        except _UnreadableError as error:
            problems.append(Problem(path.name, 0, "", str(error)))
    return sheets, problems


def _read_file(path: Path, sheets: dict[str, list[Row]], problems: list[Problem]) -> None:
    suffix = path.suffix.lower()
    if suffix == ".xlsx":
        found = read_workbook(path.read_bytes())
    elif suffix == ".csv":
        name = _normalise_header(path.stem)
        if name not in SHEETS and name not in LIBRARY_SHEETS:
            problems.append(
                Problem(
                    path.name,
                    0,
                    "",
                    f"unknown sheet; name the file one of: {', '.join(f'{s}.csv' for s in SHEETS)}",
                )
            )
            return
        found = {name: read_csv(name, path.read_bytes())}
    else:
        problems.append(Problem(path.name, 0, "", "only .csv and .xlsx files are supported"))
        return
    for name, rows in found.items():
        if name in sheets:
            problems.append(Problem(name, 0, "", f"sheet given more than once ({path.name})"))
        sheets[name] = rows


# ------------------------------------------------------------------ validation


def _check_spelling(
    row: Row, what: str, code: str, stored: Mapping[str, object], problems: list[Problem]
) -> None:
    """A code that exists with other capitals is refused (G2)."""
    if code in stored:
        return
    same = next((c for c in stored if c.lower() == code.lower()), None)
    if same is not None:
        problems.append(
            Problem(
                row.sheet,
                row.line,
                "code",
                f"{what} {code!r} exists as {same!r}; use that spelling",
            )
        )


@dataclass(frozen=True)
class _Plan:
    sources: list[tuple[Row, str, str, str]]
    assets: list[tuple[Row, AssetSpec]]
    tags: list[tuple[Row, TagSpec, str | None]]
    changes: list[FieldChange] = field(default_factory=list)


def _optional(row: Row, column: str, stored: str) -> str:
    """An optional text cell: blank or left out keeps the stored value, "-" clears it."""
    raw = row.get(column)
    if not raw:
        return stored
    return "" if raw == CLEAR else raw


def _optional_number(
    row: Row, column: str, stored: float | None, problems: list[Problem]
) -> float | None:
    raw = row.get(column)
    if not raw:
        return stored
    if raw == CLEAR:
        return None
    return _number(row, column, problems)


def _text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


def _compare(
    changes: list[FieldChange],
    row: Row,
    item: str,
    stored: Mapping[str, object] | None,
    planned: Mapping[str, object],
) -> None:
    """Record each field of an existing record that the import changes."""
    if stored is None:
        return
    for column, after in planned.items():
        before = stored.get(column)
        if before != after:
            changes.append(
                FieldChange(row.sheet, row.line, item, column, _text(before), _text(after))
            )


def _number(row: Row, column: str, problems: list[Problem]) -> float | None:
    raw = row.get(column)
    if not raw:
        problems.append(Problem(row.sheet, row.line, column, "a number is required"))
        return None
    if "," in raw and "." not in raw:
        raw = raw.replace(",", ".")  # decimal comma
    try:
        return float(raw)
    except ValueError:
        problems.append(
            Problem(row.sheet, row.line, column, f"{row.get(column)!r} is not a number")
        )
        return None


def _integer(row: Row, column: str, problems: list[Problem]) -> int | None:
    value = _number(row, column, problems)
    if value is None:
        return None
    if not value.is_integer():
        problems.append(Problem(row.sheet, row.line, column, "a whole number is required"))
        return None
    return int(value)


def _try(row: Row, column: str, problems: list[Problem], check: Any, *args: Any) -> Any:
    try:
        return check(*args)
    except RegistryError as error:
        problems.append(Problem(row.sheet, row.line, column, str(error)))
        return None


_SPARE = {None: "", True: "yes", False: "no"}
_YES_NO = {"yes": True, "no": False, "true": True, "false": False}  # a cell may be a boolean


def _yes_or_no(text: str) -> bool:
    if text.lower() not in _YES_NO:
        raise RegistryError(f"{text!r} is not yes or no")
    return _YES_NO[text.lower()]


def _basis(row: Row, kept: Mapping[str, object], problems: list[Problem]) -> CriticalityBasis:
    def cell(column: str, parse: Any) -> Any:
        text = _optional(row, column, str(kept.get(column, "")))
        return _try(row, column, problems, parse, text) if text else None

    return CriticalityBasis(
        **{c: cell(c, Consequence.parse) for c in CONSEQUENCES},
        spare_installed=cell("spare", _yes_or_no),
    )


def _stored_assets(session: Session) -> dict[str, dict[str, object]]:
    """Every asset by its code, each field as a file would give it."""
    parent = Asset.__table__.alias("parent")
    rows = session.execute(
        select(
            Asset.code,
            Asset.name,
            parent.c.code.label("parent"),
            Asset.criticality,
            AssetType.code.label("asset_type"),
            Asset.description,
            *(getattr(Asset, c) for c in CONSEQUENCES),
            Asset.spare_installed.label("spare"),
            Asset.criticality_reason,
        )
        .outerjoin(parent, parent.c.id == Asset.parent_id)
        .outerjoin(AssetType, AssetType.id == Asset.asset_type_id)
    ).mappings()
    return {
        r["code"]: {
            **{k: v or "" for k, v in r.items() if k not in ("code", "spare")},
            "spare": _SPARE[r["spare"]],
        }
        for r in rows
    }


def _check_columns(sheets: Mapping[str, list[Row]], problems: list[Problem]) -> None:
    for sheet, rows in sheets.items():
        required, optional = SHEETS[sheet]
        if not rows:
            continue
        present = set(rows[0].values)
        missing = sorted(required - present)
        unknown = sorted(present - required - optional)
        if missing:
            problems.append(Problem(sheet, 1, "", f"missing column(s): {', '.join(missing)}"))
        if unknown:
            problems.append(Problem(sheet, 1, "", f"unknown column(s): {', '.join(unknown)}"))
        if len(rows) > MAX_ROWS:
            problems.append(Problem(sheet, 0, "", f"more than {MAX_ROWS} rows"))


def _duplicates(rows: list[Row], key: Any, what: str, problems: list[Problem]) -> None:
    first_line: dict[Any, int] = {}
    for row in rows:
        k = key(row)
        if not k or (isinstance(k, tuple) and not all(k)):
            continue
        if k in first_line:
            problems.append(
                Problem(
                    row.sheet,
                    row.line,
                    "",
                    f"duplicate {what} (first given on line {first_line[k]})",
                )
            )
        else:
            first_line[k] = row.line


def validate(session: Session, sheets: Mapping[str, list[Row]]) -> tuple[_Plan, list[Problem]]:
    """Check every row against the file itself and the database. Writes nothing."""
    problems: list[Problem] = []
    for sheet in LIBRARY_SHEETS:
        if sheet in sheets:
            problems.append(
                Problem(
                    sheet,
                    0,
                    "",
                    "equipment types and roles come from the equipment library; this sheet "
                    "is no longer imported. Remove it and give each asset a library type",
                )
            )
    if problems:
        return _Plan([], [], []), problems
    _check_columns(sheets, problems)
    if problems:
        return _Plan([], [], []), problems
    changes: list[FieldChange] = []

    source_rows = sheets.get("sources", [])
    asset_rows = sheets.get("assets", [])
    tag_rows = sheets.get("tags", [])

    # Codes and tag names are unique regardless of case (G2).
    _duplicates(source_rows, lambda r: source_key(r.get("code")), "source code", problems)
    _duplicates(asset_rows, lambda r: r.get("code").lower(), "asset code", problems)
    _duplicates(
        tag_rows,
        lambda r: (r.get("source").lower(), r.get("source_name").lower()),
        "tag (source, source_name)",
        problems,
    )

    # Gateway sources (G3): registered ones, and new ones the file registers.
    registered = {source_key(c): c for c in session.scalars(select(GatewaySource.code)).all()}
    plan_sources = []
    for row in source_rows:
        code = _try(row, "code", problems, check_code, row.get("code"), "Source code")
        name = _try(row, "name", problems, check_name, row.get("name"), "Source name")
        if not (code and name):
            continue
        known = registered.get(source_key(code))
        if known is not None and known != code:
            problems.append(
                Problem(row.sheet, row.line, "code", f"source {code!r} is registered as {known!r}")
            )
        elif known is None:
            description = _optional(row, "description", "")
            _try(row, "description", problems, check_description, description)
            plan_sources.append((row, code, name, description))
            registered[source_key(code)] = code

    # Equipment types and roles: the library's, as the database holds them (G14).
    known_types = set(session.scalars(select(AssetType.code)).all())
    known_roles = {
        (t, r)
        for t, r in session.execute(
            select(AssetType.code, Role.code)
            .join(TypeRole, TypeRole.asset_type_id == AssetType.id)
            .join(Role, Role.id == TypeRole.role_id)
        ).all()
    }
    quantity_of: dict[str, str] = dict(session.execute(select(Role.code, Role.quantity)).all())

    # Assets: parents may be in the file (any order) or already in the database
    db_levels = {
        code: AssetLevel(level) for code, level in session.execute(select(Asset.code, Asset.level))
    }
    stored_assets = _stored_assets(session)
    file_assets: dict[str, tuple[Row, AssetLevel, str | None]] = {}
    specs: dict[str, tuple[Row, AssetSpec]] = {}
    for row in asset_rows:
        code = _try(row, "code", problems, check_code, row.get("code"), "Asset code")
        name = _try(row, "name", problems, check_name, row.get("name"), "Asset name")
        level = _try(row, "level", problems, AssetLevel.parse, row.get("level"))
        stored = stored_assets.get(code) if code else None
        if code:
            _check_spelling(row, "asset", code, stored_assets, problems)
        kept = stored or {}
        criticality_text = _optional(row, "criticality", str(kept.get("criticality", "")))
        criticality = (
            _try(row, "criticality", problems, Criticality.parse, criticality_text)
            if criticality_text
            else None
        )
        asset_type = _optional(row, "asset_type", str(kept.get("asset_type", ""))) or None
        parent = _optional(row, "parent", str(kept.get("parent", ""))) or None
        description = _optional(row, "description", str(kept.get("description", "")))
        _try(row, "description", problems, check_description, description)
        basis = _basis(row, kept, problems)
        # A reason belongs to the class it was given for: another class needs its own.
        same_class = (criticality or "") == kept.get("criticality", "")
        given = _optional(
            row, "criticality_reason", str(kept.get("criticality_reason", "")) if same_class else ""
        )
        reason = _try(
            row, "criticality_reason", problems, check_criticality_reason, criticality, basis, given
        )
        if asset_type and asset_type not in known_types:
            problems.append(
                Problem(
                    row.sheet, row.line, "asset_type", f"asset type {asset_type!r} is not defined"
                )
            )
        if level is not None:
            _try(row, "criticality", problems, check_criticality, level, criticality)
            if code and code in db_levels and db_levels[code] != level:
                problems.append(
                    Problem(
                        row.sheet,
                        row.line,
                        "level",
                        f"asset {code!r} already exists as a "
                        f"{db_levels[code].label}; its level cannot change",
                    )
                )
        if code and name and level is not None:
            file_assets[code] = (row, level, parent)
            specs[code] = (
                row,
                AssetSpec(
                    code, name, level, parent, criticality, asset_type, description, basis, reason
                ),
            )
            _compare(
                changes,
                row,
                code,
                stored,
                {
                    "name": name,
                    "parent": parent or "",
                    "criticality": criticality.value if criticality else "",
                    "asset_type": asset_type or "",
                    "description": description,
                    **{c: v.value if v else "" for c, v in basis.consequences.items()},
                    "spare": _SPARE[basis.spare_installed],
                    "criticality_reason": reason or "",
                },
            )

    def level_of(code: str) -> AssetLevel | None:
        if code in file_assets:
            return file_assets[code][1]
        return db_levels.get(code)

    for row, level, parent in file_assets.values():
        if parent is None:
            _try(row, "level", problems, check_parent_level, level, None)
            continue
        parent_level = level_of(parent)
        if parent_level is None:
            problems.append(
                Problem(
                    row.sheet,
                    row.line,
                    "parent",
                    f"parent {parent!r} is not in the file or the registry",
                )
            )
            continue
        _try(row, "parent", problems, check_parent_level, level, parent_level)

    ordered_assets = _parents_first(specs, file_assets, problems)

    # Tags
    known_assets = set(db_levels) | set(file_assets)
    asset_type_of: dict[str, str | None] = {
        code: spec.asset_type_code for code, (_, spec) in specs.items()
    }
    for code, type_code in session.execute(
        select(Asset.code, AssetType.code).outerjoin(AssetType, AssetType.id == Asset.asset_type_id)
    ):
        asset_type_of.setdefault(code, type_code)
    stored_tags: dict[tuple[str, str], dict[str, object]] = {
        (source, name): {
            "asset": asset_code,
            "description": description,
            "unit": unit,
            "range_lo": range_lo,
            "range_hi": range_hi,
            "interval_s": interval_s,
            "alarm_lo": alarm_lo,
            "alarm_hi": alarm_hi,
            "trip_lo": trip_lo,
            "trip_hi": trip_hi,
            "zone_ab": zone_ab,
            "zone_bc": zone_bc,
            "zone_cd": zone_cd,
            "role": role_code or "",
        }
        for (
            source,
            name,
            asset_code,
            description,
            unit,
            range_lo,
            range_hi,
            interval_s,
            alarm_lo,
            alarm_hi,
            trip_lo,
            trip_hi,
            zone_ab,
            zone_bc,
            zone_cd,
            role_code,
        ) in session.execute(
            select(
                Tag.source,
                Tag.source_name,
                Asset.code,
                Tag.description,
                Tag.unit,
                Tag.range_lo,
                Tag.range_hi,
                Tag.interval_s,
                Tag.alarm_lo,
                Tag.alarm_hi,
                Tag.trip_lo,
                Tag.trip_hi,
                Tag.zone_ab,
                Tag.zone_bc,
                Tag.zone_cd,
                Role.code,
            )
            .join(Asset, Asset.id == Tag.asset_id)
            .outerjoin(TagRoleMap, TagRoleMap.tag_id == Tag.id)
            .outerjoin(TypeRole, TypeRole.id == TagRoleMap.type_role_id)
            .outerjoin(Role, Role.id == TypeRole.role_id)
        )
    }
    plan_tags = []
    role_holders: dict[tuple[str, str], int] = {}
    stored_tag_names = {(src.lower(), name.lower()): name for src, name in stored_tags}
    for row in tag_rows:
        stored = stored_tags.get((row.get("source"), row.get("source_name")))
        kept = stored or {}
        known_name = stored_tag_names.get(
            (row.get("source").lower(), row.get("source_name").lower())
        )
        if stored is None and known_name is not None:
            problems.append(
                Problem(
                    row.sheet,
                    row.line,
                    "source_name",
                    f"tag {row.get('source_name')!r} exists as {known_name!r}; use that spelling",
                )
            )
        source = registered.get(source_key(row.get("source")))
        if source is None:
            problems.append(
                Problem(
                    row.sheet,
                    row.line,
                    "source",
                    f"gateway source {row.get('source')!r} is not registered; add it to the "
                    "sources sheet or register it on Live data",
                )
            )
        elif source != row.get("source"):
            problems.append(
                Problem(
                    row.sheet,
                    row.line,
                    "source",
                    f"source {row.get('source')!r} is registered as {source!r}; use that code",
                )
            )
        asset_code = row.get("asset")
        if asset_code not in known_assets:
            problems.append(
                Problem(
                    row.sheet,
                    row.line,
                    "asset",
                    f"asset {asset_code!r} is not in the file or the registry",
                )
            )
        range_lo = _number(row, "range_lo", problems)
        range_hi = _number(row, "range_hi", problems)
        interval = _integer(row, "interval_s", problems)
        alarm_lo = _optional_number(row, "alarm_lo", _float_or_none(kept.get("alarm_lo")), problems)
        alarm_hi = _optional_number(row, "alarm_hi", _float_or_none(kept.get("alarm_hi")), problems)
        trip_lo = _optional_number(row, "trip_lo", _float_or_none(kept.get("trip_lo")), problems)
        trip_hi = _optional_number(row, "trip_hi", _float_or_none(kept.get("trip_hi")), problems)
        zone_ab, zone_bc, zone_cd = (
            _optional_number(row, column, _float_or_none(kept.get(column)), problems)
            for column in ZONES
        )
        description = _optional(row, "description", str(kept.get("description", "")))
        role = _optional(row, "role", str(kept.get("role", ""))) or None
        if role:
            role_type = asset_type_of.get(asset_code)
            if role_type is None:
                problems.append(
                    Problem(
                        row.sheet,
                        row.line,
                        "role",
                        f"asset {asset_code!r} has no asset type, so the tag cannot have a role",
                    )
                )
            elif (role_type, role) not in known_roles:
                problems.append(
                    Problem(
                        row.sheet,
                        row.line,
                        "role",
                        f"asset type {role_type!r} has no role {role!r}",
                    )
                )
            elif (asset_code, role) in role_holders:
                problems.append(
                    Problem(
                        row.sheet,
                        row.line,
                        "role",
                        f"role {role!r} on {asset_code!r} is already given to "
                        f"the tag on line {role_holders[(asset_code, role)]}",
                    )
                )
            else:
                role_holders[(asset_code, role)] = row.line
        tag_unit = find_unit(str(row.get("unit") or ""))
        if tag_unit is None:
            problems.append(
                Problem(
                    row.sheet,
                    row.line,
                    "unit",
                    f"{row.get('unit')!r} is not a known unit of measure",
                )
            )
        elif role and role in quantity_of and not measures(tag_unit, quantity_of[role]):
            problems.append(
                Problem(
                    row.sheet,
                    row.line,
                    "unit",
                    f"{tag_unit.symbol} is {tag_unit.quantity.replace('_', ' ')}, but role "
                    f"{role!r} measures {quantity_of[role].replace('_', ' ')}",
                )
            )
        elif (zones := [c for c in ZONES if row.get(c) not in ("", CLEAR)]) and not (
            role and takes_zones(tag_unit)
        ):
            problems.append(
                Problem(
                    row.sheet,
                    row.line,
                    zones[0],
                    "zone limits are for a tag with a role that measures vibration or shaft "
                    "displacement",
                )
            )
        if range_lo is None or range_hi is None or interval is None:
            continue
        spec = _try(
            row,
            "",
            problems,
            TagSpec(
                source=row.get("source"),
                source_name=row.get("source_name"),
                asset_code=asset_code,
                unit=row.get("unit"),
                range_lo=range_lo,
                range_hi=range_hi,
                interval_s=interval,
                description=description,
                alarm_lo=alarm_lo,
                alarm_hi=alarm_hi,
                trip_lo=trip_lo,
                trip_hi=trip_hi,
                zone_ab=zone_ab,
                zone_bc=zone_bc,
                zone_cd=zone_cd,
            ).validated,
        )
        if spec is not None:
            plan_tags.append((row, spec, role))
            _compare(
                changes,
                row,
                spec.source_name,
                stored,
                {
                    "asset": spec.asset_code,
                    "description": spec.description,
                    "unit": spec.unit,
                    "range_lo": spec.range_lo,
                    "range_hi": spec.range_hi,
                    "interval_s": spec.interval_s,
                    "alarm_lo": spec.alarm_lo,
                    "alarm_hi": spec.alarm_hi,
                    "trip_lo": spec.trip_lo,
                    "trip_hi": spec.trip_hi,
                    "zone_ab": spec.zone_ab,
                    "zone_bc": spec.zone_bc,
                    "zone_cd": spec.zone_cd,
                    "role": role or "",
                },
            )

    problems.sort(key=lambda p: (list(SHEETS).index(p.sheet) if p.sheet in SHEETS else 99, p.line))
    changes.sort(key=lambda c: (list(SHEETS).index(c.sheet), c.line))
    return (
        _Plan(plan_sources, ordered_assets, plan_tags, changes),
        problems,
    )


def _float_or_none(value: object) -> float | None:
    return None if value is None else float(value)  # type: ignore[arg-type]


def _parents_first(
    specs: Mapping[str, tuple[Row, AssetSpec]],
    file_assets: Mapping[str, tuple[Row, AssetLevel, str | None]],
    problems: list[Problem],
) -> list[tuple[Row, AssetSpec]]:
    """Order assets so every parent in the file comes before its children; detect cycles."""
    ordered: list[tuple[Row, AssetSpec]] = []
    state: dict[str, str] = {}

    def visit(code: str, trail: list[str]) -> None:
        if state.get(code) == "done":
            return
        if state.get(code) == "visiting":
            row = file_assets[code][0]
            problems.append(
                Problem(
                    row.sheet,
                    row.line,
                    "parent",
                    f"circular parent chain: {' > '.join([*trail, code])}",
                )
            )
            return
        state[code] = "visiting"
        parent = file_assets[code][2]
        if parent is not None and parent in file_assets:
            visit(parent, [*trail, code])
        state[code] = "done"
        if code in specs:
            ordered.append(specs[code])

    for code in file_assets:
        visit(code, [])
    return ordered


# ------------------------------------------------------------------ import


def import_registry(
    session: Session, actor: Actor, sheets: Mapping[str, list[Row]], *, dry_run: bool = False
) -> ImportReport:
    """Validate, then apply everything in the caller's transaction.

    On any problem nothing is written. The caller's transaction makes the import atomic:
    if anything fails while applying, the caller rolls back.
    """
    authorize(actor, Permission.REGISTRY, what="registry import")
    report = ImportReport()
    plan, problems = validate(session, sheets)
    if problems:
        report.problems = problems
        return report
    report.changes = plan.changes
    # A dry run applies the plan in a savepoint and rolls it back, so its counts and any
    # refusal are exactly what the import would give.
    savepoint = session.begin_nested() if dry_run else None
    _apply_plan(session, actor, plan, report)
    if savepoint is not None:
        savepoint.rollback()
        return report
    if report.problems:
        raise ImportFailedError(report)
    report.committed = True
    return report


def _apply_plan(session: Session, actor: Actor, plan: _Plan, report: ImportReport) -> None:
    for row, code, name, description in plan.sources:
        _apply(
            report,
            row,
            partial(_register_source, session, actor, code, name, description),
        )
    for row, spec in plan.assets:
        _apply(report, row, partial(upsert_asset, session, actor, spec))
    for row, tag_spec, role_code in plan.tags:
        _apply(report, row, partial(upsert_tag, session, actor, tag_spec, role_code=role_code))


def _register_source(
    session: Session, actor: Actor, code: str, name: str, description: str
) -> Change:
    """The file's new sources only: registered ones are left out of the plan."""
    register_source(session, actor, code=code, name=name, description=description)
    return Change.CREATED


class ImportFailedError(Exception):
    """Raised when a row fails while applying, so the caller's transaction rolls back."""

    def __init__(self, report: ImportReport) -> None:
        super().__init__(report.summary())
        self.report = report


def _apply(report: ImportReport, row: Row, action: Any) -> None:
    if report.problems:
        return  # stop after the first failure; the transaction will be rolled back
    try:
        change: Change = action()
    except RegistryError as error:
        report.problems.append(Problem(row.sheet, row.line, "", str(error)))
        return
    report.count(row.sheet, change)


ROLE_CATALOGUE_COLUMNS = ("code", "name", "quantity", "unit", "description")


def export_role_catalogue(session: Session) -> str:
    """The roles of the equipment library as the database holds them, for reference when
    preparing tag files: each tag's role must be one of these. Retired roles are included."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(ROLE_CATALOGUE_COLUMNS)
    for code, name, quantity, unit, description in session.execute(
        select(Role.code, Role.name, Role.quantity, Role.unit, Role.description).order_by(Role.code)
    ):
        writer.writerow((code, name, quantity, unit, description))
    return out.getvalue()


def import_files(
    session: Session, actor: Actor, paths: Iterable[Path], *, dry_run: bool = False
) -> ImportReport:
    authorize(actor, Permission.REGISTRY, what="registry import")  # before reading anything
    sheets, problems = read_files(paths)
    if problems:
        return ImportReport(problems=problems)
    return import_registry(session, actor, sheets, dry_run=dry_run)


__all__ = [
    "FieldChange",
    "ImportFailedError",
    "ImportReport",
    "Problem",
    "Row",
    "export_role_catalogue",
    "import_files",
    "import_registry",
    "read_csv",
    "read_files",
    "read_workbook",
    "validate",
]
