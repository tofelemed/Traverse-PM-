"""The API's description, stored for those who test against it without a server (TEST-11).

`make openapi` writes docs/openapi.json. The front end checks the answers of its stand-in server
against it, and `tests/unit/test_openapi_document.py` fails when it is not what the code says.
"""

from __future__ import annotations

import json
from pathlib import Path

from pmp.api import create_app

DOCUMENT = Path(__file__).resolve().parents[2] / "docs" / "openapi.json"


def text() -> str:
    described = create_app().openapi()
    # An installation names its release in its own copy; a new number alone changes nothing here.
    described = {**described, "info": {**described["info"], "version": "current"}}
    return json.dumps(described, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    DOCUMENT.write_text(text(), encoding="utf-8")
    print(f"Wrote {DOCUMENT}")
