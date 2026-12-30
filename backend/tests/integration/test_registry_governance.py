"""Names and codes (data governance G1, G2, G3): one thing is never registered twice under
two spellings, and every tag names a registered gateway source."""

from __future__ import annotations

from pathlib import Path

import pytest

from pmp.core import Actor, Database
from pmp.registry import (
    AssetLevel,
    AssetSpec,
    Criticality,
    RegistryError,
    TagSpec,
    find_asset,
    find_tag,
    import_files,
    list_sources,
    register_source,
    resolve_tag_ids,
    upsert_asset,
    upsert_asset_type,
    upsert_tag,
)

pytestmark = pytest.mark.integration
ACTOR = Actor.system()


def _pump(db: Database) -> None:
    with db.session() as s:
        upsert_asset_type(s, ACTOR, code="pump", name="Centrifugal pump", iso_class="PU")
        upsert_asset(s, ACTOR, AssetSpec("SITE", "Site", AssetLevel.SITE))
        upsert_asset(
            s, ACTOR, AssetSpec("P-104C", "Pump", AssetLevel.EQUIPMENT, "SITE", Criticality.B)
        )
        upsert_tag(s, ACTOR, TagSpec("gw-1", "P104C.TI1064.PV", "P-104C", "°C", 0, 150, 60))


def test_codes_and_tag_names_are_one_regardless_of_case(clean_registry: Database) -> None:
    _pump(clean_registry)
    with clean_registry.session() as s:
        asset = find_asset(s, "p-104c")
        assert asset is not None
        assert asset.code == "P-104C"  # found, under its registered spelling
        tag = find_tag(s, "GW-1", "p104c.ti1064.pv")
        assert tag is not None
        assert tag.source_name == "P104C.TI1064.PV"
        # a gateway that writes the name in other capitals still reaches the tag
        assert resolve_tag_ids(s, "gw-1", ["p104c.ti1064.pv"]) == {"p104c.ti1064.pv": tag.id}
    respelled = AssetSpec("p-104c", "Pump", AssetLevel.EQUIPMENT, "SITE", Criticality.B)
    with clean_registry.session() as s, pytest.raises(RegistryError, match="use that spelling"):
        upsert_asset(s, ACTOR, respelled)
    with clean_registry.session() as s, pytest.raises(RegistryError, match="use that spelling"):
        upsert_asset_type(s, ACTOR, code="PUMP", name="Pump")
    lower = TagSpec("gw-1", "p104c.ti1064.pv", "P-104C", "°C", 0, 150, 60)
    with clean_registry.session() as s, pytest.raises(RegistryError, match="use that spelling"):
        upsert_tag(s, ACTOR, lower)


def test_a_tag_needs_a_registered_source(clean_registry: Database) -> None:
    _pump(clean_registry)
    with clean_registry.session() as s, pytest.raises(RegistryError, match="not registered"):
        upsert_tag(s, ACTOR, TagSpec("gw-9", "P104C.FI1062.PV", "P-104C", "m³/h", 0, 400, 60))
    with clean_registry.session() as s:
        register_source(s, ACTOR, code="gw-9", name="Gateway 9")
        upsert_tag(s, ACTOR, TagSpec("GW-9", "P104C.FI1062.PV", "P-104C", "m³/h", 0, 400, 60))
        tag = find_tag(s, "gw-9", "P104C.FI1062.PV")
        assert tag is not None
        assert tag.source == "gw-9"  # stored under the registered spelling
        assert {x.code: x.tags for x in list_sources(s)}["gw-9"] == 1


def test_a_file_registers_its_new_sources_and_their_tags(
    clean_registry: Database, tmp_path: Path
) -> None:
    _pump(clean_registry)
    (tmp_path / "sources.csv").write_text("code,name\ngw-1,Gateway one\ngw-5,Gateway five\n")
    (tmp_path / "tags.csv").write_text(
        "source,source_name,asset,unit,range_lo,range_hi,interval_s\n"
        "gw-5,P104C.PI1.PV,P-104C,barg,0,40,60\n"
    )
    files = [tmp_path / "sources.csv", tmp_path / "tags.csv"]
    with clean_registry.session() as s:
        report = import_files(s, ACTOR, files)
    assert report.committed, report.summary()
    assert dict(report.counts["sources"]) == {"created": 1}  # gw-1 is already registered
    with clean_registry.session() as s:
        assert {x.code: x.tags for x in list_sources(s)}["gw-5"] == 1


def test_a_near_miss_of_a_registered_source_is_refused(clean_registry: Database) -> None:
    with clean_registry.session() as s:
        register_source(s, ACTOR, code="gw-site-c-01", name="Site C")
    for typo in ("GW-SITE-C-01", "gw_site_c_1", "gw-site-c-001"):
        with clean_registry.session() as s, pytest.raises(RegistryError, match="registered as"):
            register_source(s, ACTOR, code=typo, name="Again")


def test_the_import_preview_catches_spellings_and_sources(
    clean_registry: Database, tmp_path: Path
) -> None:
    _pump(clean_registry)
    (tmp_path / "sources.csv").write_text("code,name\ngw-1,Gateway one\ngw-4,Gateway four\n")
    (tmp_path / "tags.csv").write_text(
        "source,source_name,asset,unit,range_lo,range_hi,interval_s\n"
        "gw-1,p104c.ti1064.pv,P-104C,°C,0,150,60\n"
        "gw-7,P104C.X.PV,P-104C,°C,0,150,60\n"
        "gw-4,P104C.Y.PV,P-104C,°C,0,150,60\n"
    )
    files = [tmp_path / f"{n}.csv" for n in ("sources", "tags")]
    with clean_registry.session() as s:
        report = import_files(s, ACTOR, files, dry_run=True)
    found = {(p.sheet, p.line): p.message for p in report.problems}
    assert "exists as 'P104C.TI1064.PV'" in found[("tags", 2)]
    assert "not registered" in found[("tags", 3)]
    assert ("tags", 4) not in found  # gw-4 is registered by the file itself
