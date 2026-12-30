"""ISO 14224 reference codes: equipment classes for asset types, failure-mode codes for the
failure-mode library (PHI-001 §5.2 names ISO 14224 as the taxonomy for both).

The codes live in reference/iso14224.json with PMP's own short descriptions, not the
standard's text, so a site can check them against its licensed copy and correct or extend
the file without a code change.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from pmp.registry.domain import RegistryError

REFERENCE_FILE = Path(__file__).parent / "reference" / "iso14224.json"


@dataclass(frozen=True)
class IsoCode:
    code: str
    name: str
    category: str = ""


@cache
def _load() -> dict[str, tuple[IsoCode, ...]]:
    raw = json.loads(REFERENCE_FILE.read_text(encoding="utf-8"))
    return {
        "classes": tuple(
            IsoCode(c["code"], c["name"], c.get("category", "")) for c in raw["equipment_classes"]
        ),
        "modes": tuple(IsoCode(m["code"], m["name"]) for m in raw["failure_modes"]),
    }


def iso_equipment_classes() -> tuple[IsoCode, ...]:
    return _load()["classes"]


def iso_failure_modes() -> tuple[IsoCode, ...]:
    return _load()["modes"]


def require_iso_class(code: str | None) -> str | None:
    """An ISO 14224 equipment class code, upper-cased; None or blank means not classified."""
    if code is None or not code.strip():
        return None
    found = code.strip().upper()
    if found not in {c.code for c in iso_equipment_classes()}:
        raise RegistryError(
            f"{code.strip()!r} is not an ISO 14224 equipment class in the reference list"
        )
    return found


def require_iso_failure_mode(code: str | None) -> str | None:
    """An ISO 14224 failure-mode code, upper-cased; None or blank means none applies."""
    if code is None or not code.strip():
        return None
    found = code.strip().upper()
    if found not in {m.code for m in iso_failure_modes()}:
        raise RegistryError(f"{code.strip()!r} is not an ISO 14224 failure-mode code in the list")
    return found
