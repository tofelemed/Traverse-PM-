"""The stored description of the API is the one the code gives (TEST-11)."""

from __future__ import annotations

import runpy
from pathlib import Path

TOOL = Path(__file__).resolve().parents[2] / "tools" / "openapi_document.py"


def test_the_stored_description_of_the_api_is_current() -> None:
    tool = runpy.run_path(str(TOOL))
    stored = tool["DOCUMENT"].read_text(encoding="utf-8")
    # Compared as a whole: a difference of 28,000 lines would take minutes to print.
    assert (stored == tool["text"]()) is True, "docs/openapi.json is out of date: `make openapi`"
