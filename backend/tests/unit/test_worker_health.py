"""The health check of the worker: a worker that does not score is seen (ARC §10.3, NFR-REL-02)."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
import time
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from pmp import cli
from pmp.core import Database
from pmp.scoring import Scheduler, scheduler

COMPOSE = Path(__file__).parents[3] / "deploy" / "compose.yaml"


def _beats(monkeypatch: pytest.MonkeyPatch, *, leads: bool, works: bool) -> int:
    """How often a worker says it is alive in its first three rounds."""
    beats: list[bool] = []
    rounds: list[bool] = []
    stop = threading.Event()

    def wait(_seconds: float) -> bool:
        rounds.append(True)
        if len(rounds) == 3:
            stop.set()
        return stop.is_set()

    def tick() -> list[object]:
        if not works:
            raise RuntimeError("no scores today")
        return []

    monkeypatch.setattr(stop, "wait", wait)
    monkeypatch.setattr(scheduler, "try_advisory_lock", lambda *_: leads)
    monkeypatch.setattr(scheduler, "holds_advisory_lock", lambda *_: True)
    engine = SimpleNamespace(connect=lambda: nullcontext())
    worker = Scheduler(
        cast(Database, SimpleNamespace(engine=engine)), alive=lambda: beats.append(True)
    )
    monkeypatch.setattr(worker, "tick", tick)
    worker.run_forever(stop)
    return len(beats)


def test_only_a_worker_that_scores_or_stands_by_says_it_is_alive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _beats(monkeypatch, leads=True, works=True) == 3
    assert _beats(monkeypatch, leads=False, works=True) == 3
    assert _beats(monkeypatch, leads=True, works=False) == 0


def test_the_stack_asks_for_the_age_of_the_workers_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    worker = re.split(r"\n  worker:\n", COMPOSE.read_text())[1].split("\n  backup:\n")[0]
    (check,) = re.findall(r'- -c\n\s+- "(.+)"', worker)
    assert f"'{cli.HEARTBEAT}'" in check
    file = tmp_path / "alive"
    check = check.replace(str(cli.HEARTBEAT), str(file))

    def healthy() -> bool:
        done = subprocess.run([sys.executable, "-c", check], check=False, capture_output=True)
        return done.returncode == 0

    assert not healthy()  # it has not scored yet
    monkeypatch.setattr(cli, "HEARTBEAT", file)
    cli._heartbeat()
    assert healthy()
    os.utime(file, (time.time() - 600,) * 2)
    assert not healthy()

    monkeypatch.setattr(cli, "HEARTBEAT", tmp_path / "missing" / "alive")
    cli._heartbeat()  # nowhere to write it: scoring goes on
