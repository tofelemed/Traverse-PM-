import { api } from "./client";

export type ForecastTarget = "di" | "actual" | "residual" | "corrected";
export type ThresholdKind = "warning" | "alert" | "alarm" | "zone" | "trip" | "custom";
export type Reference = "median" | "p90";
export type Urgency = "Immediate" | "High" | "Medium" | "Low" | "None";

/** A time-to-threshold forecast (UC-11, UCS §6.8), as stored with its alert. */
export interface Forecast {
  id: number;
  model_id: number;
  version_id: number;
  alert_id: number | null;
  target: ForecastTarget;
  tag_id: number | null;
  tag: string | null;
  threshold_kind: ThresholdKind;
  threshold: number;
  direction: "up" | "down";
  window_days: number;
  at: string; // crossing times count from here
  fit: {
    method: "linear" | "power" | "exponential" | "levelling" | null;
    params: Record<string, number>; // see fitValue
    r2: number | null;
  };
  points: number;
  valid: boolean;
  reason: string | null;
  median_h: number | null;
  lower_h: number | null;
  upper_h: number | null; // null: beyond reach
  crossing_at: string | null;
  onset_at?: string | null; // when the change began; null: before the window, or no trend
  urgency: Urgency;
  summary: string;
  // The load-corrected value's reference operating point: the median or P90 of the model's
  // estimate over training, or the sensor median for versions trained before it was stored.
  reference_basis: "estimate_median" | "estimate_p90" | "sensor_median" | null;
  reference_value: number | null;
  series: { ts: string; value: number }[];
  created_at: string;
  created_by: number | null;
}

export interface ForecastIn {
  model_id: number;
  target: ForecastTarget;
  tag_id?: number | null;
  threshold_kind: ThresholdKind;
  threshold?: number | null;
  direction?: "up" | "down" | null;
  window_days: number;
  alert_id?: number | null;
  reference?: Reference;
}

export function runForecast(body: ForecastIn): Promise<Forecast> {
  return api<Forecast>("/forecasts", { method: "POST", body });
}

/** A model's forecasts, newest first, without the readings they were fitted to (`series`). */
export function fetchForecasts(
  modelId: number,
  limit: number,
  signal?: AbortSignal,
): Promise<Forecast[]> {
  return api<Forecast[]>("/forecasts", {
    query: { model_id: modelId, limit, series: false },
    signal,
  });
}

export function fetchForecast(id: number, signal?: AbortSignal): Promise<Forecast> {
  return api<Forecast>(`/forecasts/${id}`, { signal });
}
