import type { Forecast, Urgency } from "../../api/forecasts";
import type { Point, TrendData } from "../../components/trendOptions";
import type { Alert, SensorNow } from "../../api/types";
import { HORIZON_H, timeLeft } from "../../app/actBy";
import { formatDateTime, formatEntered, formatLimit } from "../../app/format";
import { upperFirst } from "../../app/words";

const HOUR = 3_600_000;
const DAY = 24 * HOUR;
const STEPS = 60;

export const WINDOW_CHOICES = [1, 3, 7] as const; // PHI-001 §12.2: 7 days, or 24 h and 3 days

/** "18 h", "6.5 d": a median time to threshold. */
export function medianText(hours: number): string {
  if (hours < 1) return "now";
  if (hours < 48) return `${Math.round(hours)} h`;
  const days = hours / 24;
  return `${days < 10 ? days.toFixed(1) : Math.round(days)} d`;
}

/** "4–9 d", "6–30 h", "18 h to beyond 30 d": an 80 % interval in hours from now (wireframes 02
 * and 04). */
export function intervalText(from: number, upper: number | null): string {
  const lower = Math.max(from, 0);
  if (upper === null || upper > HORIZON_H)
    return `${medianText(lower)} to beyond ${medianText(HORIZON_H)}`;
  if (upper === 0) return "limit passed";
  if (upper < 0) return "expected by now";
  if (upper < 1) return "under 1 h";
  if (upper < 48)
    return Math.round(lower) === Math.round(upper)
      ? `about ${Math.round(upper)} h`
      : `${Math.round(lower)}–${Math.round(upper)} h`;
  return `${Math.floor(lower / 24)}–${Math.ceil(upper / 24)} d`;
}

/** The alert list's "Forecast urgency" ("High, 4–9 d"), hours from now; "—" without a
 * forecast. */
export function urgencyText(
  urgency: Urgency | null | undefined,
  lower: number | null | undefined,
  upper: number | null | undefined,
  median?: number | null,
): string {
  if (!urgency) return "—";
  if (urgency === "None") return "None";
  if (lower == null || lower > HORIZON_H)
    return `${urgency}, not reached within ${medianText(HORIZON_H)}`;
  // the median crossing is beyond the horizon, or never comes
  if (median == null || median > HORIZON_H)
    return `${urgency}, ${medianText(lower)} at the earliest`;
  return `${urgency}, ${intervalText(lower, upper ?? null)}`;
}

/** The fitted curve at `t` days from the forecast time. */
export function fitValue(fit: Forecast["fit"], t: number): number {
  const p = fit.params;
  if (p.age_days) {
    // flat until the change, then growing (pmp.prognostics.domain)
    const u = Math.max(1 + t / p.age_days, 0);
    const grown =
      fit.method === "linear" || fit.method === "power"
        ? u ** p.rate!
        : Math.expm1(p.rate! * u) / Math.expm1(p.rate!);
    return p.level! + p.size! * grown;
  }
  // stored before the change was located
  if (fit.method === "exponential") return p.c! + p.a! * Math.exp(p.b! * t);
  return p.a! + p.b! * t;
}

/** When the limit may be reached: "between 2 Jan 04:24 and 2 Jan 13:45". */
export function crossingText(f: Forecast): string | undefined {
  const when = (h: number) => formatDateTime(new Date(Date.parse(f.at) + h * HOUR));
  if (f.lower_h === null) return undefined;
  return f.upper_h === null
    ? `${when(f.lower_h)} at the earliest`
    : `between ${when(f.lower_h)} and ${when(f.upper_h)}`;
}

/** "exponential fit, 7-day window, R² 0.91" (PDS §4.4). */
export function methodText(f: Forecast): string {
  const window = `${Number(f.window_days.toFixed(1))}-day window`;
  if (!f.fit.method) return window;
  const r2 = f.fit.r2 === null ? "" : `, R² ${f.fit.r2.toFixed(2)}`;
  return `${f.fit.method === "levelling" ? "levelling-off" : f.fit.method} fit, ${window}${r2}`;
}

/**
 * The forecast chart (PDS §3.4 "Forecast", ForecastChart): the fitted history, a dashed
 * projection from the forecast time to beyond the median crossing, the 80 % interval as a
 * cone (the projection run faster to cross at the interval's lower bound and slower to
 * cross at its upper bound), the threshold and a line at the median crossing.
 */
export function forecastChart(f: Forecast): { data: TrendData; from: number; to: number } {
  const at = Date.parse(f.at);
  const actual: Point[] = f.series.map((p) => [Date.parse(p.ts), p.value]);
  const from = actual.length ? actual[0]![0] : at - f.window_days * DAY;
  const limits =
    f.threshold_kind === "warning" ? { warning: [f.threshold] } : { alert: [f.threshold] };
  if (!f.valid || f.median_h === null || !f.fit.method) {
    return { data: { actual, limits }, from, to: at };
  }
  const median = f.median_h;
  const horizon = Math.max(median * 1.3, Math.min(f.upper_h ?? median * 2, median * 2), 1);
  const now = fitValue(f.fit, 0);
  const span = Math.abs(f.threshold - now) || 1;
  const up = f.direction === "up";
  const clamp = (v: number) =>
    up
      ? Math.min(Math.max(v, now - span), f.threshold + span / 2)
      : Math.max(Math.min(v, now + span), f.threshold - span / 2);
  const predicted: Point[] = [];
  const band: [number, number, number][] = [];
  for (let i = 0; i <= STEPS; i += 1) {
    const hours = (horizon * i) / STEPS;
    const t = at + hours * HOUR;
    const days = hours / 24;
    predicted.push([t, clamp(fitValue(f.fit, days))]);
    const fast =
      f.lower_h && f.lower_h > 0 ? fitValue(f.fit, (days * median) / f.lower_h) : f.threshold;
    const slow = f.upper_h ? fitValue(f.fit, (days * median) / f.upper_h) : now;
    const a = clamp(fast);
    const b = clamp(slow);
    band.push([t, Math.min(a, b), Math.max(a, b)]);
  }
  return {
    data: {
      actual,
      predicted,
      band,
      limits,
      markers: [{ t: at + median * HOUR, name: "Median crossing" }],
    },
    from,
    to: at + horizon * HOUR,
  };
}

/**
 * The target a forecast opens on (PHI-001 §12.3): the last forecast's; else a sensor alert's
 * own sensor; else the sensor contributing most to the latest cycle; else the DI.
 */
export function defaultTarget(
  sensors: readonly SensorNow[],
  alert: Alert | undefined,
  last: Forecast | undefined,
): string {
  // the alert being looked at comes first: a sensor alert forecasts its own sensor
  if (alert?.kind === "sensor" && sensors.some((s) => s.tag_id === alert.tag_id))
    return String(alert.tag_id);
  if (last) return last.target === "di" ? "di" : String(last.tag_id);
  const top = topContributor(sensors);
  return top ? String(top.tag_id) : "di";
}

/** The stored forecast the tab opens on. Its settings open on the same target, so that they
 * never describe another forecast than the one on screen. */
export function openingForecast(
  forecasts: readonly Forecast[],
  alert: Alert | undefined,
  now = Date.now(),
): Forecast | undefined {
  const own = alert?.kind === "sensor" ? alert.tag_id : null;
  return (
    statedForecast(forecasts, alert, now) ?? forecasts.find((f) => own === null || f.tag_id === own)
  );
}

function topContributor(sensors: readonly SensorNow[]): SensorNow | undefined {
  return [...sensors]
    .filter((s) => (s.contribution ?? 0) > 0)
    .sort((a, b) => (b.contribution ?? 0) - (a.contribution ?? 0))[0];
}

/**
 * The alert a forecast is stored with, setting its urgency (PHI-001 §12): only that alert's
 * own forecast. A DI alert's is on the DI or on its most important sensor (the top
 * contributor); a sensor alert's is on its sensor. Any other forecast is exploratory: it is
 * sent with no alert, and the server stores it only with an alert on the same target.
 */
export function forecastAlertId(
  alert: Alert | undefined,
  modelId: number,
  target: string,
  sensors: readonly SensorNow[],
): number | null {
  if (!alert || alert.model_id !== modelId) return null;
  if (alert.kind === "sensor") return target === String(alert.tag_id) ? alert.id : null;
  const top = topContributor(sensors);
  return target === "di" || (top && target === String(top.tag_id)) ? alert.id : null;
}

/** Forecasts are repeated every 6 h: an older one is no longer of the machine as it is. */
const FRESH_MS = 12 * HOUR;

/** "forecast of 31 Dec 23:45" where the newest there is has grown old; else nothing. */
export function oldForecast(at: string | null | undefined, now = Date.now()): string | null {
  if (!at || now - Date.parse(at) < FRESH_MS) return null;
  return `forecast of ${formatDateTime(new Date(at))}`;
}

/**
 * The forecast a page may state. For an alert: the one the server gives with it. Without an
 * alert: a recent one of the Deviation Index against its alert limit. Any other is somebody's
 * trial and stays on the Time to limit tab.
 */
export function statedForecast(
  forecasts: readonly Forecast[],
  alert: Alert | undefined,
  now = Date.now(),
): Forecast | undefined {
  if (alert) return forecasts.find((f) => f.id === alert.forecast_id);
  return forecasts.find(
    (f) => f.target === "di" && f.threshold_kind === "alert" && now - Date.parse(f.at) < FRESH_MS,
  );
}

/** "alarm 95 °C", "alert limit 30.2 %": the limit a forecast is about. */
export function limitName(f: Forecast, unit?: string | null): string {
  const kind = {
    alarm: "alarm",
    zone: "zone D",
    trip: "trip",
    alert: "alert limit",
    warning: "warning limit",
    custom: "limit",
  }[f.threshold_kind];
  const u = f.target === "di" ? "%" : (unit ?? "");
  const calculated = f.threshold_kind === "alert" || f.threshold_kind === "warning";
  const value = calculated ? formatLimit(f.threshold) : formatEntered(f.threshold);
  return `${kind} ${value}${u ? ` ${u}` : ""}`;
}

/** "High, 4–9 d to alarm 95 °C" from now, or why there is no time to give. */
export function forecastLine(f: Forecast, unit?: string | null, now = Date.now()): string {
  const limit = limitName(f, unit);
  const { lower, median, upper } = timeLeft(f, now);
  if (!f.valid) return `No trend towards ${limit}`;
  if (lower === null || lower > HORIZON_H)
    return `${f.urgency}, ${limit} not reached within ${medianText(HORIZON_H)}`;
  if (median === null || median > HORIZON_H)
    return lower < 1
      ? `${f.urgency}, ${limit} possible from now on`
      : `${f.urgency}, ${medianText(lower)} to ${limit} at the earliest`;
  if (upper === 0) return `${upperFirst(limit)} already passed`;
  if (upper !== null && upper < 0) return `${f.urgency}, ${limit} expected by now`;
  return `${f.urgency}, ${intervalText(lower, upper)} to ${limit}`;
}
