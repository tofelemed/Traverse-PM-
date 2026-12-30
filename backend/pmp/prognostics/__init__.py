"""prognostics.

Trend fitting, time-to-threshold forecasts, urgency and scheduled forecasts.

Public interface of the module (ARC-001 §4.1). Other modules may import only
what this file exports, never the module's internal files.
"""

from pmp.core import RetainedRecords
from pmp.prognostics.domain import (
    BOOTSTRAP,
    MIN_POINTS,
    Fit,
    Forecast,
    ForecastError,
    Method,
    Urgency,
    UrgencyBands,
    fit_trend,
    forecast,
)
from pmp.prognostics.service import (
    DEFAULT_WINDOW_DAYS,
    WINDOW_DAYS,
    ForecastRequest,
    ForecastView,
    Reference,
    ReferenceBasis,
    Target,
    ThresholdKind,
    describe,
    get_forecast,
    interval_text,
    latest_for_alerts,
    list_forecasts,
    median_text,
    run_forecast,
)

# Stored forecasts past their period.
FORECAST_RECORDS = RetainedRecords("forecasts", "forecast", "created_at")

__all__ = [
    "BOOTSTRAP",
    "DEFAULT_WINDOW_DAYS",
    "FORECAST_RECORDS",
    "MIN_POINTS",
    "WINDOW_DAYS",
    "Fit",
    "Forecast",
    "ForecastError",
    "ForecastRequest",
    "ForecastView",
    "Method",
    "Reference",
    "ReferenceBasis",
    "Target",
    "ThresholdKind",
    "Urgency",
    "UrgencyBands",
    "describe",
    "fit_trend",
    "forecast",
    "get_forecast",
    "interval_text",
    "latest_for_alerts",
    "list_forecasts",
    "median_text",
    "run_forecast",
]
