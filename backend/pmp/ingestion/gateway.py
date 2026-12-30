"""The Traverse OT gateway's MQTT format: one value per message. No database imports.

The production gateway publishes every value on its own topic:

    OT/<site>/<area>/<line>/<device>/<group>/<item>

for example `OT/SITE-A/FCS01/Flow/FIC1001/PIDParams/PV`, with a JSON object that repeats
the identity: `value`, `unit`, `quality`, `ts`, `source`, `device`, `site`, `item`.

In the registry the gateway source is the site and the tag is `<device>.<item>`, so the
example is tag `FIC1001.PV` of source `SITE-A`. A pump's `.../PMP-101/diagnostics/Pressure`
is `PMP-101.Pressure`. Topic and payload carry the identity twice; where they differ the
message is refused, because either could be the wrong one.
"""

from __future__ import annotations

import json
from collections.abc import Collection
from dataclasses import dataclass

from pydantic import ValidationError

from pmp.ingestion.domain import MAX_STATUS_CODE, SampleIn

ROOT = "OT"
LEVELS = 7
DEFAULT_TOPICS = ("OT/+/+/+/+/PIDParams/+",)
# Controller tuning, not process values: acknowledged without being stored.
DEFAULT_IGNORED = frozenset({"P", "I", "D", "GW"})
_QUALITY = {"GOOD": "Good", "UNCERTAIN": "Uncertain", "BAD": "Bad"}


@dataclass(frozen=True)
class Point:
    source: str
    sample: SampleIn


@dataclass(frozen=True)
class Refusal:
    source: str
    reason: str
    detail: str


def _quality(raw: object) -> int | str:
    """Good, Uncertain or Bad in any case, or an OPC UA StatusCode. Anything else, or no
    quality at all, is Bad: a value of unknown quality is kept but never scored as good."""
    if isinstance(raw, str):
        return _QUALITY.get(raw.strip().upper(), "Bad")
    if isinstance(raw, int) and not isinstance(raw, bool) and 0 <= raw <= MAX_STATUS_CODE:
        return raw
    return "Bad"


def parse_point(
    topic: str, payload: bytes, ignored: Collection[str] = DEFAULT_IGNORED
) -> Point | Refusal | None:
    """One message as a sample, a refusal with its reason, or None for an ignored item."""
    levels = topic.split("/")
    if len(levels) != LEVELS or levels[0] != ROOT:
        return Refusal(topic[:100], "malformed", f"not a gateway topic: {topic[:200]}")
    site, device, item = levels[1], levels[4], levels[6]
    if not site or not device or not item:
        return Refusal(site or topic[:100], "malformed", f"empty topic level: {topic[:200]}")
    if item in ignored:
        return None
    try:
        data = json.loads(payload)
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        return Refusal(site, "malformed", f"{device}.{item}: not JSON: {error}")
    if not isinstance(data, dict):
        return Refusal(site, "malformed", f"{device}.{item}: not a JSON object")
    for key, expected in (("site", site), ("device", device), ("item", item)):
        found = data.get(key)
        # older gateway builds leave a field out or send it empty
        if found not in (None, "") and str(found).casefold() != expected.casefold():
            return Refusal(
                site, "source_mismatch", f"payload {key} {str(found)[:100]!r} on {topic[:200]}"
            )
    try:
        sample = SampleIn.model_validate(
            {
                "tag": f"{device}.{item}",
                "ts": data.get("ts"),
                "v": data.get("value"),
                "q": _quality(data.get("quality")),
            }
        )
    except ValidationError as error:
        first = error.errors()[0]
        where = ".".join(str(p) for p in first["loc"])
        return Refusal(site, "malformed", f"{device}.{item}: {where}: {first['msg']}"[:500])
    return Point(site, sample)
