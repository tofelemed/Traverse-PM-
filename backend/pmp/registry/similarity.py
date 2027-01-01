"""Look-alike names: a new role or equipment type that probably repeats an existing one
("Discharge temperature" beside discharge_temp, "Centrifugal pumps" beside Centrifugal
pump). Duplicates split failure modes, templates and rules between two codes for one
thing, so they are caught before they are saved.

Names and codes are compared as words: lower case, separators dropped, common engineering
abbreviations expanded (temp, vib, press, brg, de, nde ...) and plural s removed. Two are
alike when their words match, one's words are all in the other's, or the spellings are
nearly the same, unless they differ in a word that tells measurements apart (non-drive
end, the Y probe, outlet, mass flow ...).
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher

ABBREVIATIONS = {
    "temp": "temperature",
    "t": "temperature",
    "tmp": "temperature",
    "vib": "vibration",
    "vibr": "vibration",
    "press": "pressure",
    "pres": "pressure",
    "p": "pressure",
    "dp": "differential pressure",
    "brg": "bearing",
    "de": "drive end",
    "nde": "non drive end",
    "disch": "discharge",
    "dis": "discharge",
    "suc": "suction",
    "suct": "suction",
    "lo": "lube oil",
    "amps": "current",
    "amp": "current",
    "spd": "speed",
    "lvl": "level",
    "flw": "flow",
    "pos": "position",
    "displ": "displacement",
    "comp": "compressor",
    "pmp": "pump",
}
# Words that make two otherwise equal names different measurements on purpose: the
# non-drive end, the Y probe, the 2x component, the outlet, the mass flow.
DISTINCT = frozenset(
    {
        "non",
        "x",
        "y",
        "z",
        "a",
        "b",
        "c",
        "1",
        "2",
        "3",
        "4",
        "1x",
        "2x",
        "phase",
        "inlet",
        "outlet",
        "in",
        "out",
        "suction",
        "discharge",
        "supply",
        "return",
        "mass",
        "volume",
        "standard",
        "axial",
        "radial",
        "upstream",
        "downstream",
        "high",
        "low",
        "min",
        "max",
        "primary",
        "secondary",
        "upper",
        "lower",
        "left",
        "right",
        "front",
        "rear",
        "differential",
    }
)
_WORD = re.compile(r"[a-z0-9]+")
NEAR = 0.88  # spelling similarity above which two names are taken as the same


def words(text: str) -> tuple[str, ...]:
    """The words of a name or code, expanded and singular."""
    out: list[str] = []
    for word in _WORD.findall(text.lower()):
        for part in ABBREVIATIONS.get(word, word).split():
            if len(part) > 3 and part.endswith("s") and not part.endswith("ss"):
                part = part[:-1]
            out.append(part)
    return tuple(out)


def alike(a: str, b: str) -> bool:
    """Whether two names or codes probably mean the same thing."""
    wa, wb = words(a), words(b)
    if not wa or not wb:
        return False
    if wa == wb:
        return True
    sa, sb = set(wa), set(wb)
    if (sa ^ sb) & DISTINCT:
        return False  # they differ in a word that tells two measurements apart
    if len(sa) > 1 and len(sb) > 1 and (sa <= sb or sb <= sa) and abs(len(sa) - len(sb)) <= 1:
        return True
    return SequenceMatcher(None, " ".join(wa), " ".join(wb)).ratio() >= NEAR


def look_alikes(code: str, name: str, existing: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """The (code, name) pairs among `existing` that the new code or name resembles; an exact
    code match is not a look-alike (it is the same entry)."""
    found = []
    for other_code, other_name in existing:
        if other_code == code:
            continue
        if any(alike(x, y) for x in (code, name) for y in (other_code, other_name) if x and y):
            found.append((other_code, other_name))
    return found
