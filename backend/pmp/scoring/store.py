"""Scores and sensor outputs as the module handles them; `series.py` stores them."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, NamedTuple

SCORE_SERIES = ("di", "health")
OUTPUT_SERIES = ("actual", "predicted", "residual", "q", "z")
RUNNING = "Running"

type Row = Mapping[str, Any]


@dataclass(frozen=True)
class OutputRecord:
    """One sensor's outputs at one cycle, with its data-quality state (UCS §6.1)."""

    tag_id: int
    actual: float | None
    predicted: float | None
    residual: float | None
    q: float | None
    z: float | None
    contribution: float | None
    dq_status: str
    dq_rule: str | None
    used: bool


@dataclass(frozen=True)
class ScoreRecord:
    """One version's cycle: the score and the outputs of its sensors."""

    model_id: int
    version_id: int
    ts: datetime
    status: str
    band: str
    di: float | None
    health: float | None
    coverage: float
    envelope_flag: bool | None
    reason: str | None
    outputs: tuple[OutputRecord, ...] = ()


class LatestScore(NamedTuple):
    band: str
    di: float | None
    health: float | None


class StatusRun(NamedTuple):
    """Consecutive cycles, `first` to `last`, with the same status; `outside` marks Running
    cycles outside the training envelope."""

    first: datetime
    last: datetime
    status: str
    reason: str | None
    outside: bool


class UnusedRun(NamedTuple):
    first: datetime
    last: datetime
    status: str
    rule: str | None
