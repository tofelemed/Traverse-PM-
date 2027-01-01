"""reporting.

Report queries and exports (read models only).

Public interface of the module (ARC-001 §4.1). Other modules may import only
what this file exports, never the module's internal files.
"""

from pmp.reporting.comparison import (
    Comparison,
    ComparisonError,
    Machine,
    Measurement,
    compare,
)
from pmp.reporting.indicators import (
    TARGET_FALSE_PER_MODEL_WEEK,
    Breakdown,
    Group,
    Indicators,
    RepeatedFinding,
    breakdown,
    case_indicators,
    repeated_findings,
)
from pmp.reporting.quality import AlertQuality, Sourced, alert_quality
from pmp.reporting.risk import OpenRisk, open_risks

__all__ = [
    "TARGET_FALSE_PER_MODEL_WEEK",
    "AlertQuality",
    "Breakdown",
    "Comparison",
    "ComparisonError",
    "Group",
    "Indicators",
    "Machine",
    "Measurement",
    "OpenRisk",
    "RepeatedFinding",
    "Sourced",
    "alert_quality",
    "breakdown",
    "case_indicators",
    "compare",
    "open_risks",
    "repeated_findings",
]
