"""Registry import against PostgreSQL (FR-REG-03, plan 1.1 "Done when")."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import func, select

from pmp.core import Actor, AuditLog, Database
from pmp.registry import (
    Consequence,
    CriticalityBasis,
    ImportReport,
    count_assets,
    get_asset,
    import_files,
    list_ancestors,
    list_tags,
    role_gaps,
)

pytestmark = pytest.mark.integration
ACTOR = Actor.system()
DEMO = Path(__file__).resolve().parents[3] / "data" / "demo" / "registry"
DEMO_CSVS = [DEMO / f"{name}.csv" for name in ("sources", "assets", "tags")]


def _import(db: Database, paths: list[Path], *, dry_run: bool = False) -> ImportReport:
    with db.session() as session:
        return import_files(session, ACTOR, paths, dry_run=dry_run)


def _audit_count(db: Database) -> int:
    with db.session() as session:
        return session.scalar(select(func.count()).select_from(AuditLog)) or 0


def test_demo_hierarchy_imports_from_csv(equipment_library: Database) -> None:
    report = _import(equipment_library, DEMO_CSVS)

    assert report.ok, report.summary()
    assert report.committed
    assert report.counts["assets"]["created"] == 16
    assert report.counts["tags"]["created"] == 60
    with equipment_library.session() as s:
        k101 = get_asset(s, "K-101")
        assert k101.asset_type_code == "centrifugal_compressor"
        assert [a.code for a in list_ancestors(s, "K-101")] == ["DEMO", "SITE-A", "SA-AMM"]
        assert len(list_tags(s, "K-101")) == 18
        # every sensor of the standard set; the library knows 14 more that few compressors have
        gaps = role_gaps(s, "K-101")
        assert len(gaps) == 14
        assert not {"de_vibration_x", "thrust_pad_temp", "seal_gas_dp"} & set(gaps)
        assert "speed" not in role_gaps(s, "P-104A")
        assert len(role_gaps(s, "P-205")) == 20  # a small pump with only 4 sensors


def test_demo_hierarchy_imports_from_the_workbook(equipment_library: Database) -> None:
    report = _import(equipment_library, [DEMO / "registry.xlsx"])
    assert report.ok, report.summary()
    with equipment_library.session() as s:
        assert count_assets(s) == 16
        assert len(list_tags(s)) == 60


def test_reimporting_the_same_file_changes_nothing(equipment_library: Database) -> None:
    _import(equipment_library, DEMO_CSVS)
    audit_before = _audit_count(equipment_library)

    report = _import(equipment_library, [DEMO / "registry.xlsx"])

    assert report.ok, report.summary()
    assert report.counts["assets"]["unchanged"] == 16
    assert report.counts["tags"]["unchanged"] == 60
    assert _audit_count(equipment_library) == audit_before


def test_dry_run_validates_without_writing(equipment_library: Database) -> None:
    report = _import(equipment_library, DEMO_CSVS, dry_run=True)
    assert report.ok
    assert not report.committed
    with equipment_library.session() as s:
        assert count_assets(s) == 0


def test_bad_file_is_rejected_with_line_numbers_and_nothing_is_written(
    clean_registry: Database, tmp_path: Path
) -> None:
    (tmp_path / "assets.csv").write_text(
        "code,name,level,parent,criticality\n"
        "SITE-A,Site A,site,,\n"  # line 2: fine
        "U-1,Unit 1,plant,SITE-A,\n"  # line 3: unknown level
        "P-1,Pump 1,equipment,U-9,B\n"  # line 4: parent missing
        "P-2,Pump 2,equipment,SITE-A,\n"  # line 5: equipment without criticality
        "SITE-A,Again,site,,\n"  # line 6: duplicate code
    )
    (tmp_path / "tags.csv").write_text(
        "source,source_name,asset,unit,range_lo,range_hi,interval_s\n"
        "gw,T1,SITE-A,°C,150,0,60\n"  # line 2: range upside down
        "gw,T2,NOPE,°C,0,10,60\n"  # line 3: unknown asset
        "gw,T3,SITE-A,°C,zero,10,60\n"  # line 4: not a number
    )

    report = _import(clean_registry, [tmp_path / "assets.csv", tmp_path / "tags.csv"])

    assert not report.ok
    assert not report.committed
    found = {(p.sheet, p.line) for p in report.problems}
    assert {("assets", 3), ("assets", 4), ("assets", 5), ("assets", 6)} <= found
    assert {("tags", 2), ("tags", 3), ("tags", 4)} <= found
    assert ("assets", 2) not in found
    assert "line 3" in report.summary()
    with clean_registry.session() as s:
        assert count_assets(s) == 0  # SITE-A on line 2 was valid but nothing was written


def test_circular_parents_in_a_file_are_reported(clean_registry: Database, tmp_path: Path) -> None:
    (tmp_path / "assets.csv").write_text(
        "code,name,level,parent\nSITE-A,Site A,site,\nA-1,Area 1,area,A-2\nA-2,Area 2,area,A-1\n"
    )
    report = _import(clean_registry, [tmp_path / "assets.csv"])
    assert not report.ok


def test_five_hundred_assets_import(clean_registry: Database, tmp_path: Path) -> None:
    lines = ["code,name,level,parent,criticality", "SITE-X,Site X,site,,"]
    for u in range(20):
        lines.append(f"U-{u},Unit {u},unit,SITE-X,")
        lines += [f"E-{u}-{e},Equipment {u}-{e},equipment,U-{u},C" for e in range(24)]
    lines.append("E-EXTRA,Extra,equipment,U-0,A")
    (tmp_path / "assets.csv").write_text("\n".join(lines) + "\n")

    report = _import(clean_registry, [tmp_path / "assets.csv"])

    assert report.ok, report.summary()
    assert report.counts["assets"]["created"] == 502
    with clean_registry.session() as s:
        assert count_assets(s) == 502
        assert len(list_ancestors(s, "E-19-23")) == 2


def test_a_blank_cell_keeps_the_stored_value_and_a_dash_clears_it(
    clean_registry: Database, tmp_path: Path
) -> None:
    assets = tmp_path / "assets.csv"
    tags = tmp_path / "tags.csv"
    assets.write_text("code,name,level,description\nSITE-A,Site A,site,North works\n")
    tags.write_text(
        "source,source_name,asset,unit,range_lo,range_hi,interval_s,description,alarm_hi,trip_hi\n"
        "gw,T1,SITE-A,°C,0,150,60,Bearing,120,130\n"
        "gw,T2,SITE-A,°C,0,150,60,Casing,110,\n"
    )
    assert _import(clean_registry, [assets, tags]).ok

    assets.write_text("code,name,level\nSITE-A,Site A,site\n")  # column left out: kept
    tags.write_text(
        "source,source_name,asset,unit,range_lo,range_hi,interval_s,description,alarm_hi,trip_hi\n"
        "gw,T1,SITE-A,°C,0,150,60,,,\n"  # blank cells: kept
        "gw,T2,SITE-A,°C,0,150,60,-,-,-\n"  # dashes: cleared
    )
    preview = _import(clean_registry, [assets, tags], dry_run=True)
    assert preview.ok
    assert dict(preview.counts["tags"]) == {"unchanged": 1, "updated": 1}  # as the import
    assert [(c.item, c.column, c.before, c.after) for c in preview.changes] == [
        ("T2", "description", "Casing", ""),
        ("T2", "alarm_hi", "110", ""),
    ]
    report = _import(clean_registry, [assets, tags])
    assert report.ok
    assert "alarm_hi 110 → (blank)" in report.summary()
    with clean_registry.session() as s:
        assert get_asset(s, "SITE-A").description == "North works"
        found = {t.source_name: t for t in list_tags(s)}
    assert (found["T1"].description, found["T1"].alarm_hi) == ("Bearing", 120.0)
    assert (found["T1"].trip_hi, found["T2"].trip_hi) == (130.0, None)
    assert (found["T2"].description, found["T2"].alarm_hi) == ("", None)


def test_zone_limits_come_with_a_vibration_role(
    equipment_library: Database, tmp_path: Path
) -> None:
    (tmp_path / "assets.csv").write_text(
        "code,name,level,parent,criticality,asset_type\nS,S,site,,,\n"
        "P-1,Pump,equipment,S,A,centrifugal_pump\n"
    )
    header = "source,source_name,asset,unit,range_lo,range_hi,interval_s,role,zone_bc,zone_cd\n"
    good = "gw,VI-1,P-1,mm/s,0,20,60,de_vibration,4,8\n"
    tags = tmp_path / "tags.csv"
    tags.write_text(header + good + "gw,TI-1,P-1,°C,0,150,60,de_bearing_temp,4,\n")
    refused = _import(equipment_library, [tmp_path / "assets.csv", tags])
    assert [p.line for p in refused.problems] == [3]
    assert "zone limits are for" in refused.problems[0].message
    tags.write_text(header + good)
    assert _import(equipment_library, [tmp_path / "assets.csv", tags]).ok
    with equipment_library.session() as s:
        (tag,) = list_tags(s, "P-1")
    assert (tag.zones.ab, tag.zones.bc, tag.zones.cd) == (None, 4.0, 8.0)


def test_the_reason_for_a_criticality_is_imported(clean_registry: Database, tmp_path: Path) -> None:
    file = tmp_path / "assets.csv"
    columns = "code,name,level,parent,criticality,safety,production,spare,criticality_reason\n"
    site = "SITE-A,Site A,site,,,,,,\n"

    def load(row: str, columns: str = columns) -> ImportReport:
        file.write_text(columns + site + row)
        return _import(clean_registry, [file])

    unexplained = load("P-1,Pump,equipment,SITE-A,C,low,High,no,\n")
    assert [(p.line, p.column) for p in unexplained.problems] == [(3, "criticality_reason")]
    wrong = load("P-1,Pump,equipment,SITE-A,A,severe,High,perhaps,\n")
    assert [p.column for p in wrong.problems] == ["safety", "spare"]

    assert load("P-1,Pump,equipment,SITE-A,C,low,High,no,Due for removal\n").ok
    again = load("P-1,Pump,equipment,SITE-A,C,low,High,no,Due for removal\n")
    assert dict(again.counts["assets"]) == {"unchanged": 2}
    # A file from before these columns keeps the answers, and the reason of the same class only.
    old = "code,name,level,parent,criticality\n"
    site = "SITE-A,Site A,site,,\n"
    assert dict(load("P-1,Pump,equipment,SITE-A,C\n", old).counts["assets"]) == {"unchanged": 2}
    assert not load("P-1,Pump,equipment,SITE-A,B\n", old).ok
    assert load("P-1,Pump,equipment,SITE-A,A\n", old).ok
    with clean_registry.session() as s:
        pump = get_asset(s, "P-1")
    assert pump.basis == CriticalityBasis(
        safety=Consequence.LOW, production=Consequence.HIGH, spare_installed=False
    )
    assert pump.criticality_reason is None


def test_a_file_cannot_add_types_or_roles(equipment_library: Database, tmp_path: Path) -> None:
    """Data governance G14: types and roles come from the equipment library only."""
    (tmp_path / "asset_types.csv").write_text("code,name\nscrew_compressor,Screw compressor\n")
    (tmp_path / "roles.csv").write_text("asset_type,code,name,unit\nfan,oil_dp,Oil dP,bar\n")
    report = _import(equipment_library, [tmp_path / "asset_types.csv", tmp_path / "roles.csv"])
    assert {p.sheet for p in report.problems} == {"asset_types", "roles"}
    assert all("equipment library" in p.message for p in report.problems)
    assert not report.committed
