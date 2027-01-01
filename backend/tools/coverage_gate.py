"""Coverage gate: each module keeps the line coverage it has reached (NFR-MAIN-01).

Run after `pytest --cov=pmp`. Coverage is measured for the whole package, so files no test
imports count as uncovered. NFR-MAIN-01 asks for 80 % of the analytics modules; each module
has its own limit, about two points below what its tests reach, because one figure over
several modules would let one of them lose its tests unnoticed.
"""

from __future__ import annotations

import sys
from collections import defaultdict
from pathlib import Path

import coverage

LIMITS = {
    "alerting": 95,
    "api": 93,
    "calculated": 93,
    "cases": 91,
    "content": 80,
    "core": 93,
    "dataquality": 96,
    "demo": 80,
    "diagnostics": 94,
    "ingestion": 88,
    "loops": 94,
    "modelling": 95,
    "notifications": 87,
    "prognostics": 91,
    "registry": 93,
    "reporting": 80,
    "scoring": 94,
}


def module_of(path: str) -> str | None:
    """The module a file belongs to; None for the command line and scripts beside them."""
    parts = Path(path).parts
    inside = parts[len(parts) - parts[::-1].index("pmp") :]
    return inside[0] if len(inside) > 1 else None


def problems(reached: dict[str, float]) -> list[str]:
    missing = [f"{m}: no limit in tools/coverage_gate.py" for m in sorted(reached.keys() - LIMITS)]
    return missing + [
        f"{module}: {reached.get(module, 0.0):.1f} % is below {limit} %"
        for module, limit in LIMITS.items()
        if reached.get(module, 0.0) < limit
    ]


def measured() -> dict[str, float]:
    cov = coverage.Coverage()
    cov.load()
    lines: dict[str, int] = defaultdict(int)
    missed: dict[str, int] = defaultdict(int)
    for path in cov.get_data().measured_files():
        module = module_of(path)
        if module is not None:
            _, statements, _, missing, _ = cov.analysis2(path)
            lines[module] += len(statements)
            missed[module] += len(missing)
    return {m: 100 * (1 - missed[m] / lines[m]) for m in sorted(lines) if lines[m]}


def main() -> int:
    reached = measured()
    for module, share in reached.items():
        print(f"{module:<15}{share:6.1f} %   limit {LIMITS.get(module, 0)} %")
    found = problems(reached)
    for problem in found:
        print(f"FAILED: {problem}")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
