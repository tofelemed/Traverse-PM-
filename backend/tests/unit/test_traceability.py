"""docs/traceability.md names, for every requirement that is met, a test that proves it (TEST-10).

Read here: that each named test exists, and that no met requirement is without one. Whether a
test proves its requirement is for the person who adds the row to see.
"""

from __future__ import annotations

import re
from functools import cache
from pathlib import Path

ROOT = Path(__file__).parents[3]
TABLE = (ROOT / "docs" / "traceability.md").read_text()
MET = re.compile(r"Met|Built|Fixed|Gap, fixed|Partly")
MEASURED = re.compile(r"make perf-")
# `integration/test_cases.py::test_x` under backend/tests; `src/app/live.test.tsx::title` and
# `e2e/fleet.spec.ts::title` under frontend, by the beginning of the title; `make target`.
TEST = re.compile(
    r"`(?P<file>(?:unit|integration|src|e2e|e2e-live)/[\w./-]+\.(?:py|tsx?))(?:::(?P<name>[^`]+))?`"
)
TARGET = re.compile(r"`make (?P<target>[\w-]+)`")


@cache
def _source(file: str) -> str | None:
    folder = "backend/tests" if file.startswith(("unit/", "integration/")) else "frontend"
    path = ROOT / folder / file
    return path.read_text() if path.is_file() else None


def _exists(file: str, name: str | None) -> bool:
    source = _source(file)
    if source is None or name is None:
        return source is not None
    if file.endswith(".py"):
        return re.search(rf"^(?:async )?def {re.escape(name)}\(", source, re.MULTILINE) is not None
    return (
        re.search(rf"\b(?:test|it)(?:\.each\(.*?\))?\(\s*[\"'`]{re.escape(name)}", source)
        is not None
    )


def _requirements() -> dict[str, tuple[str, str]]:
    """Of every functional and non-functional requirement, its state and its proof."""
    found = {}
    for line in TABLE.splitlines():
        if re.match(r"\| N?FR-", line):
            cells = [cell.strip() for cell in re.split(r"(?<!\\)\|", line)[1:-1]]
            assert len(cells) == 6, line[:60]
            found[cells[0]] = (cells[3], cells[5])
    return found


def test_every_named_test_exists() -> None:
    named = [(m["file"], m["name"]) for m in TEST.finditer(TABLE)]
    assert len(named) > 100
    assert [(file, name) for file, name in named if not _exists(file, name)] == []

    targets = set(re.findall(r"^([\w-]+):", (ROOT / "Makefile").read_text(), re.MULTILINE))
    assert {m["target"] for m in TARGET.finditer(TABLE)} - targets == set()


def test_a_met_requirement_names_the_test_that_proves_it() -> None:
    requirements = _requirements()
    assert len(requirements) == 85
    met = {key: proof for key, (state, proof) in requirements.items() if MET.match(state)}
    assert len(met) > 65
    assert [
        key
        for key, proof in met.items()
        if not (
            TEST.search(proof) or ("measured" in requirements[key][0] and MEASURED.search(proof))
        )
    ] == []
