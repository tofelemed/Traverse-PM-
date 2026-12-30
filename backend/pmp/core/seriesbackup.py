"""Backup and restore of the time-series store (ADR-0001), through the same REST service
as every other access, so it needs neither a stop of the server nor its files.

A copy is a list, `pmp-<time>-series.json`, of Parquet files under `series/`. Each file
holds one period of one branch: a day of samples, scores or sensor outputs, or thirty days
of an hourly roll-up. The list keeps the count and the sums the server calculated for the
period. A later backup asks for them again, and writes only the periods that changed since;
for the others its list names the file that is there. Files no list names are deleted.

A restore loads the newest periods first, so the platform can be used before the older
history is back.

A change that leaves the count and every sum of a period as they were is not noticed. PMP
makes none: late values add rows, and a re-score changes the numbers.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from pmp.core.retention import RetainedTable
from pmp.core.timeseries import TimeSeriesStore

logger = logging.getLogger(__name__)

FOLDER = "series"
SUFFIX = "-series.json"
_FORMAT = 1
_DAY = timedelta(days=1)
_ANSWER = 300_000  # rows read with one query, about: an answer is held in memory
_ROWS = 20_000  # rows sent in one request
_WRITERS = 4
_ARROW = {
    "DOUBLE": pa.float64(),
    "FLOAT": pa.float32(),
    "INT32": pa.int32(),
    "INT64": pa.int64(),
    "BOOLEAN": pa.bool_(),
    "TEXT": pa.string(),
}
_NUMBERS = {"DOUBLE", "FLOAT", "INT32", "INT64"}


class SeriesBackupError(Exception):
    """A copy that cannot be made or loaded (the message says why)."""


@dataclass(frozen=True)
class Branch:
    name: str
    counted: str  # a measurement every row has
    days: int  # per file


@dataclass(frozen=True)
class SeriesFile:
    branch: str
    start: int  # in the server's time units, as `end`, which is excluded
    end: int
    totals: list[float | None]  # rows, then the sum of each number (Totals below)
    path: str  # relative to the backup folder
    rows: int


def branches_of(tables: Sequence[RetainedTable]) -> list[Branch]:
    """The branches of the modules' time series: raw rows by the day, roll-ups by 30."""
    out = []
    for table in tables:
        if table.counted is not None:
            out += [Branch(table.raw, table.counted, 1), Branch(table.hourly, "n", 30)]
    return out


# ------------------------------------------------------------------ backup


def save_series(
    store: TimeSeriesStore, tables: Sequence[RetainedTable], target_dir: Path, name: str
) -> Path:
    """Write the copy `name`; returns its list."""
    known = {(f.branch, f.start, f.end): f for f in _newest_list(target_dir)}
    files: list[SeriesFile] = []
    types: dict[str, dict[str, str]] = {}
    written = 0
    for branch in branches_of(tables):
        measures = _types(store, branch)
        if not measures:
            continue
        types[branch.name] = measures
        for start, end in _periods(store, branch):
            # Asked for before the rows are read: a write in between shows next time.
            totals = _totals(store, branch, measures, start, end)
            if not totals[0]:
                continue
            old = known.get((branch.name, start, end))
            if old is not None and old.totals == totals and (target_dir / old.path).is_file():
                files.append(old)
                continue
            day = store.moment(start).strftime("%Y%m%d")
            path = f"{FOLDER}/{branch.name}/{day}-{name.removeprefix('pmp-')}.parquet"
            rows = _export(store, branch, measures, start, end, target_dir / path, int(totals[0]))
            files.append(SeriesFile(branch.name, start, end, totals, path, rows))
            written += 1
    content = {
        "format": _FORMAT,
        "ticks": store.ticks,
        "types": types,
        "files": [asdict(f) for f in files],
    }
    target = target_dir / f"{name}{SUFFIX}"
    partial = target.with_name(target.name + ".partial")
    partial.write_text(json.dumps(content))
    partial.rename(target)
    logger.info("Time series: %d periods, %d of them written now", len(files), written)
    return target


def collect_unused(target_dir: Path) -> list[str]:
    """Delete the files that no list names."""
    folder = target_dir / FOLDER
    if not folder.is_dir():
        return []
    used = {f.path for path in target_dir.glob(f"*{SUFFIX}") for f in _read(path)[1]}
    removed = []
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        relative = path.relative_to(target_dir).as_posix()
        if relative not in used:
            path.unlink()
            removed.append(relative)
    return removed


def _types(store: TimeSeriesStore, branch: Branch) -> dict[str, str]:
    """Each measurement of the branch and its type (the same for every device)."""
    rows = store.query(f"show timeseries {store.database}.{branch.name}.**").columns
    names = rows.get("Timeseries", [])
    found = zip(names, rows.get("DataType", []), strict=True)
    return dict(sorted({n.rsplit(".", 1)[1]: t for n, t in found}.items()))


def _periods(store: TimeSeriesStore, branch: Branch) -> Iterator[tuple[int, int]]:
    c = branch.counted
    rows = store.query(
        f"select min_time({c}), max_time({c}) from {store.database}.{branch.name}.** "
        "align by device"
    ).columns
    firsts = [t for t in rows.get(f"min_time({c})", []) if t is not None]
    lasts = [t for t in rows.get(f"max_time({c})", []) if t is not None]
    if not firsts:
        return
    step = branch.days * 86_400 * store.ticks
    for start in range(min(firsts) // step * step, max(lasts) + 1, step):
        yield start, start + step


def _totals(
    store: TimeSeriesStore, branch: Branch, measures: dict[str, str], start: int, end: int
) -> list[float | None]:
    """The rows in [start, end), and the sum of every numeric measurement."""
    wanted = [f"count({branch.counted})"]
    wanted += [f"sum({m})" for m, kind in measures.items() if kind in _NUMBERS]
    level = store.database.count(".") + 1
    columns = store.query(
        f"select {', '.join(wanted)} from {store.database}.{branch.name}.** "
        f"where time >= {start} and time < {end} group by level = {level}"
    ).columns
    # The columns are named by pattern, `sum(root.*.score.*.*.di)`: told apart by both ends.
    found = {
        (name.split("(", 1)[0], name.rstrip(")").rsplit(".", 1)[1]): values[0]
        for name, values in columns.items()
        if values
    }
    out: list[float | None] = []
    for expression in wanted:
        kind, measure = expression.rstrip(")").split("(")
        out.append(found.get((kind, measure)))
    return out


def _export(
    store: TimeSeriesStore,
    branch: Branch,
    measures: dict[str, str],
    start: int,
    end: int,
    path: Path,
    expected: int,
) -> int:
    schema = pa.schema(
        [("device", pa.string()), ("time", pa.int64())]
        + [(m, _ARROW[kind]) for m, kind in measures.items()]
    )
    prefix = f"{store.database}.{branch.name}."
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    step = -((start - end) // -(-expected // _ANSWER))
    total = 0
    try:
        with pq.ParquetWriter(partial, schema, compression="zstd") as writer:
            for low in range(start, end, step):
                rows = store.query(
                    f"select {', '.join(measures)} from {prefix}** where time >= {low} "
                    f"and time < {min(low + step, end)} align by device"
                )
                if not rows.times:
                    continue
                devices = [d.removeprefix(prefix) for d in rows.columns["Device"]]
                # A measurement without any value here is left out of the answer.
                empty = [None] * len(devices)
                values = [rows.columns.get(m, empty) for m in measures]
                columns = [devices, rows.times, *values]
                arrays = [
                    pa.array(c, type=field.type) for c, field in zip(columns, schema, strict=True)
                ]
                writer.write_table(pa.Table.from_arrays(arrays, schema=schema))
                total += len(devices)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    partial.rename(path)
    return total


# ------------------------------------------------------------------ restore


def check_copy(store: TimeSeriesStore, listed: Path) -> None:
    """Raise unless the copy is whole and this server can take it."""
    content, files = _read(listed)
    if content["ticks"] != store.ticks:
        raise SeriesBackupError(
            f"The copy counts {content['ticks']} time units a second and this server "
            f"{store.ticks}: set its timestamp_precision as it was"
        )
    missing = [f.path for f in files if not (listed.parent / f.path).is_file()]
    if missing:
        raise SeriesBackupError(f"{len(missing)} files are missing, the first is {missing[0]}")
    store.prepare()
    if store.query(f"show devices {store.database}.** limit 1").columns.get("Device"):
        raise SeriesBackupError(
            f"{store.database} already has time series: restore only into an empty database "
            f"(`delete database {store.database}` empties it)"
        )


def load_series(
    store: TimeSeriesStore,
    listed: Path,
    progress: Callable[[str], None] = logger.info,
) -> int:
    """Load a copy into a database without time series; returns the rows loaded."""
    check_copy(store, listed)
    content, files = _read(listed)
    loaded = 0
    files.sort(key=lambda f: f.end, reverse=True)
    with ThreadPoolExecutor(_WRITERS) as pool:
        for number, file in enumerate(files, 1):
            types = content["types"][file.branch]
            rows = _load(store, listed.parent / file.path, file.branch, types, pool)
            if rows != file.rows:
                raise SeriesBackupError(f"{file.path} has {rows} rows instead of {file.rows}")
            loaded += rows
            since = store.moment(file.start)
            progress(f"{number} of {len(files)}: {file.branch} from {since:%Y-%m-%d}")
    return loaded


def _load(
    store: TimeSeriesStore,
    path: Path,
    branch: str,
    types: dict[str, str],
    pool: ThreadPoolExecutor,
) -> int:
    prefix = f"{store.database}.{branch}."
    measures = list(types.items())

    def send(batch: pa.RecordBatch) -> int:
        columns: dict[str, list[Any]] = batch.to_pydict()
        values = list(zip(*(columns[m] for m, _ in measures), strict=True))
        devices = [prefix + d for d in columns["device"]]
        store.insert(measures, devices, columns["time"], values)
        return len(devices)

    with pq.ParquetFile(path) as file:
        total = 0
        for group in range(file.num_row_groups):  # one in memory at a time
            batches = file.read_row_group(group).to_batches(max_chunksize=_ROWS)
            total += sum(pool.map(send, batches))
        return total


# ------------------------------------------------------------------ lists


def _read(path: Path) -> tuple[dict[str, Any], list[SeriesFile]]:
    if not path.is_file():
        raise SeriesBackupError(f"No such list of time series: {path}")
    content = json.loads(path.read_text())
    if content.get("format") != _FORMAT:
        raise SeriesBackupError(f"{path.name} was written by another version of PMP")
    return content, [SeriesFile(**f) for f in content["files"]]


def _newest_list(target_dir: Path) -> list[SeriesFile]:
    lists = sorted(target_dir.glob(f"pmp-*{SUFFIX}"))
    return _read(lists[-1])[1] if lists else []
