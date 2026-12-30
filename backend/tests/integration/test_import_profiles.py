"""Import profiles: one data source's history files read with their own columns, format,
time zone, tag names and units (UC-02)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import text

from pmp.core import Actor, Database
from pmp.ingestion import (
    BackfillOptions,
    ProfileError,
    delete_profile,
    get_profile,
    list_profiles,
    resolve_profile,
    run_backfill,
    save_profile,
)
from pmp.registry import AssetLevel, AssetSpec, Criticality, TagSpec, upsert_asset, upsert_tag

pytestmark = pytest.mark.integration
ACTOR = Actor.system()
SOURCE = "gw-site-b"
NOW = datetime(2026, 11, 24, tzinfo=UTC)
DCS = {
    "layout": "long",
    "ts_column": "Timestamp",
    "tag_column": "Point",
    "value_column": "Val",
    "quality_column": "Status",
    "delimiter": ";",
    "decimal": ",",
    "ts_format": "%d/%m/%Y %H:%M",
    "timezone": "Asia/Dubai",
}


@pytest.fixture
def db(clean_ingestion: Database) -> Database:
    with clean_ingestion.session() as s:
        s.execute(text("TRUNCATE import_profile RESTART IDENTITY"))
        upsert_asset(s, ACTOR, AssetSpec("SITE-B", "Site B", AssetLevel.SITE))
        upsert_asset(
            s, ACTOR, AssetSpec("P-410", "P-410", AssetLevel.EQUIPMENT, "SITE-B", Criticality.A)
        )
        upsert_tag(s, ACTOR, TagSpec(SOURCE, "P-410.TI1.PV", "P-410", "°C", 0, 150, 60))
        upsert_tag(s, ACTOR, TagSpec(SOURCE, "P-410.PI2.PV", "P-410", "bar", 0, 40, 60))
    return clean_ingestion


def _save(db: Database, **changes: object) -> int:
    fields: dict[str, object] = {
        "name": "DCS export",
        "source": SOURCE,
        "settings": DCS,
        "aliases": {"P410_TI_01": "P-410.TI1.PV", "P410_PI_02": "P-410.PI2.PV"},
        "units": {"P-410.TI1.PV": {"from_unit": "°F"}, "P-410.PI2.PV": {"from_unit": "psi"}},
        **changes,
    }
    with db.session() as s:
        return save_profile(s, ACTOR, now=NOW, **fields).id  # type: ignore[arg-type]


def _options(db: Database, profile_id: int) -> BackfillOptions:
    with db.session() as s:
        profile = get_profile(s, profile_id)
        resolved = resolve_profile(s, SOURCE, profile)
    assert resolved.problems == []
    return BackfillOptions(
        SOURCE,
        aliases=resolved.aliases,
        conversions=resolved.conversions,
        **{k: v for k, v in DCS.items() if k != "layout"},  # type: ignore[arg-type]
    )


def _samples(db: Database) -> list[tuple[str, datetime, float]]:
    with db.session() as s:
        rows = s.execute(
            text(
                "SELECT t.source_name, s.ts, s.value FROM sample s JOIN tag t ON t.id = s.tag_id "
                "ORDER BY t.source_name, s.ts"
            )
        )
        return [(r[0], r[1], round(r[2], 3)) for r in rows]


def test_a_dcs_export_loads_through_its_profile(db: Database, tmp_path: Path) -> None:
    profile_id = _save(db)
    path = tmp_path / "dcs.csv"
    path.write_text(
        "Timestamp;Point;Val;Status\n"
        "01/10/2026 04:00;P410_TI_01;212,0;Good\n"
        "01/10/2026 04:01;P410_TI_01;1.022,0;Good\n"
        "01/10/2026 04:00;P410_PI_02;145,0377;Good\n"
        "31/02/2026 04:00;P410_PI_02;1,0;Good\n"
        "01/10/2026 04:00;P410_XX_99;1,0;Good\n"
    )
    report = run_backfill(db, path, _options(db, profile_id))
    assert (report.rows_read, report.loaded, report.rejected) == (5, 3, 2)
    assert dict(report.rejected_by_reason) == {"invalid_timestamp": 1, "unregistered_tag": 1}
    assert dict(report.unmapped) == {"P410_XX_99": 1}  # the file's name, to add as an alias
    four_dubai = datetime(2026, 10, 1, 0, 0, tzinfo=UTC)  # 04:00 in Dubai (UTC+4)
    assert _samples(db) == [
        ("P-410.PI2.PV", four_dubai, 10.0),  # 145.0377 psi
        ("P-410.TI1.PV", four_dubai, 100.0),  # 212 °F
        ("P-410.TI1.PV", four_dubai.replace(minute=1), 550.0),  # 1 022 °F, digit grouping
    ]


def test_a_wide_export_uses_the_aliases_as_column_names(db: Database, tmp_path: Path) -> None:
    profile_id = _save(db, settings={**DCS, "layout": "wide"})
    options = _options(db, profile_id)
    path = tmp_path / "wide.csv"
    path.write_text("Timestamp;P410_TI_01;P410_PI_02\n01/10/2026 04:00;32,0;14,50377\n")
    report = run_backfill(db, path, options)
    assert (report.loaded, report.rejected) == (2, 0)
    assert [v for _, _, v in _samples(db)] == [1.0, 0.0]


def test_a_profile_is_checked_against_the_registry(db: Database) -> None:
    with pytest.raises(ProfileError) as refused:
        _save(
            db,
            settings={**DCS, "decimal": ";", "timezone": "Mars/Olympus", "ts_format": "dd/mm"},
            aliases={"X": "P-410.NOPE.PV"},
            units={"P-410.TI1.PV": {"from_unit": "bar"}},
        )
    assert refused.value.problems == [
        "The decimal mark is a point or a comma",
        "The decimal mark and the separator must differ",
        "A time format uses strftime codes such as %d/%m/%Y %H:%M",
        "Unknown time zone 'Mars/Olympus'; use a name such as Asia/Dubai",
    ]
    with pytest.raises(ProfileError) as refused:
        _save(
            db,
            aliases={"X": "P-410.NOPE.PV"},
            units={"P-410.TI1.PV": {"from_unit": "bar"}, "P-410.PI2.PV": {"scale": 0}},
        )
    assert refused.value.problems == [
        "Units for P-410.PI2.PV: A custom conversion needs a non-zero scale and a finite offset",
    ]
    with pytest.raises(ProfileError) as refused:
        _save(db, aliases={"X": "P-410.NOPE.PV"}, units={"P-410.TI1.PV": {"from_unit": "bar"}})
    assert refused.value.problems == [
        "Alias 'X': P-410.NOPE.PV is not a registered tag of gw-site-b",
        "Units for P-410.TI1.PV: bar (pressure) cannot be converted to °C (temperature)",
    ]


def test_profiles_are_named_once_changed_and_removed(db: Database) -> None:
    first = _save(db)
    with pytest.raises(ProfileError, match="already exists"):
        _save(db)
    changed = _save(db, profile_id=first, units={"P-410.TI1.PV": {"scale": 2, "offset": 1}})
    assert changed == first
    with db.session() as s:
        (profile,) = list_profiles(s)
        assert profile.units["P-410.TI1.PV"].scale == 2
        assert resolve_profile(s, SOURCE, profile).conversions == {"P-410.TI1.PV": (2.0, 1.0)}
        delete_profile(s, ACTOR, first)
        assert list_profiles(s) == []
