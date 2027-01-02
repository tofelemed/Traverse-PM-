"""prognostics.

Trend fitting, time-to-threshold forecasts, urgency and scheduled forecasts.

Public interface of the module (ARC-001 §4.1). Other modules may import only
what this file exports, never the module's internal files.
"""

from pmp.core import RetainedRecords
from pmp.prognostics.automatic import forecast_alerts, keep_alert_forecasts
from pmp.prognostics.domain import (
    MIN_POINTS,
    NOT_REACHED,
    Fit,
    Forecast,
    ForecastError,
    Method,
    Urgency,
    UrgencyBands,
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
    TimeLeft,
    describe,
    get_forecast,
    interval_text,
    latest_for_alerts,
    latest_for_models,
    list_forecasts,
    median_text,
    resting_models,
    run_forecast,
    time_left,
)

# Stored forecasts past their period.
FORECAST_RECORDS = RetainedRecords("forecasts", "forecast", "created_at")

__all__ = [
    "DEFAULT_WINDOW_DAYS",
    "FORECAST_RECORDS",
    "MIN_POINTS",
    "NOT_REACHED",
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
    "TimeLeft",
    "Urgency",
    "UrgencyBands",
    "describe",
    "forecast",
    "forecast_alerts",
    "get_forecast",
    "interval_text",
    "keep_alert_forecasts",
    "latest_for_alerts",
    "latest_for_models",
    "list_forecasts",
    "median_text",
    "resting_models",
    "run_forecast",
    "time_left",
]
