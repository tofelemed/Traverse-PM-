"""Historian compression on a history import (PHI-001 §5.2, §15)."""

from __future__ import annotations

import json

import pandas as pd

from pmp.ingestion.backfill import FLATLINE_RUN, BackfillReport, _count_repeats


def chunk(values: list[float], start: int, tag_id: int = 1) -> pd.DataFrame:
    ts = pd.date_range("2026-01-01", periods=len(values), freq="min", tz="UTC")
    return pd.DataFrame({"tag_id": tag_id, "ts": ts + pd.Timedelta(minutes=start), "value": values})


def test_repeats_and_runs_carry_over_chunks() -> None:
    report = BackfillReport()
    _count_repeats(chunk([1, 1, 1, 2, 2], 0), report)
    _count_repeats(chunk([2, 2, 3, 3, 3, 3], 5), report)
    r = report.repeats[1]
    assert (r.samples, r.repeats, r.longest) == (11, 8, 4)


def test_a_compressed_export_is_reported_and_a_live_one_is_not() -> None:
    report = BackfillReport(tag_names={1: "TI-1", 2: "PI-2"})
    held = [50.0] * (FLATLINE_RUN + 5) + [51.0] * 10  # one value held past the flatline window
    moving = [50.0 + 0.01 * i for i in range(len(held))]
    _count_repeats(pd.concat([chunk(held, 0, 1), chunk(moving, 0, 2)]), report)
    (found,) = report.compression()
    assert found["tag"] == "TI-1"
    assert found["longest_run"] == FLATLINE_RUN + 5
    assert "compression? TI-1" in report.summary()


def test_a_file_out_of_time_order_restarts_the_run() -> None:
    report = BackfillReport()
    _count_repeats(chunk([5] * 10, 100), report)
    _count_repeats(chunk([5] * 10, 0), report)  # earlier times: not a continuation
    assert report.repeats[1].longest == 10


def test_a_flatline_across_chunks_reports_plain_numbers() -> None:
    """The run carried into a chunk was a numpy integer; stored in a job result it crashed
    the worker. Every figure must be a plain int that JSON holds."""
    report = BackfillReport(tag_names={1: "TI-1"})
    _count_repeats(chunk([7.0] * FLATLINE_RUN, 0), report)
    _count_repeats(chunk([7.0] * 10 + [8.0], FLATLINE_RUN), report)
    r = report.repeats[1]
    assert r.longest == FLATLINE_RUN + 10
    assert all(type(x) is int for x in (r.samples, r.repeats, r.run, r.longest))
    json.dumps(report.compression())
