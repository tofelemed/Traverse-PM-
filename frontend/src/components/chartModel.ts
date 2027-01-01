import { createContext, useContext, useEffect, useState } from "react";

import { formatDateTime, formatDuration, formatTime, momentAt, wallTime } from "../app/format";
import { displayTimeZone } from "../app/timeRange";

/** A time window in epoch milliseconds. */
export interface Win {
  from: number;
  to: number;
}

/** Something that happened at a moment, drawn as a marker above the plot. */
export interface ChartEvent {
  t: number;
  /** Until when it lasted (an alert until it cleared); drawn as a bar in the event lane. */
  until?: number;
  kind: EventKind;
  title: string;
  detail?: string;
  /** Where a click on the marker goes. */
  href?: string;
}

export type EventKind =
  | "alert"
  | "warning"
  | "cleared"
  | "ack"
  | "case-open"
  | "case-closed"
  | "deploy"
  | "forecast"
  | "work"
  | "maintenance";

export const EVENT_LABEL: Record<EventKind, string> = {
  alert: "Alert raised",
  warning: "Warning raised",
  cleared: "Back to normal",
  ack: "Acknowledged",
  "case-open": "Case opened",
  "case-closed": "Case closed",
  deploy: "Model in service",
  forecast: "Forecast",
  work: "Action done",
  maintenance: "Maintenance",
};

/** A shaded horizontal zone of values, such as the alert zone above the alert limit. */
export interface Zone {
  lo: number;
  hi: number;
  tone: "neutral" | "warning" | "danger"; // Healthy is neutral, never green (PHI-001 §8.4)
  label: string;
}

export const MIN_SPAN = 30 * 60_000;

export function clampWin(w: Win, extent: Win): Win {
  const span = Math.min(Math.max(w.to - w.from, MIN_SPAN), extent.to - extent.from);
  let from = Math.max(extent.from, Math.min(w.from, extent.to - span));
  if (!Number.isFinite(from)) from = extent.from;
  return { from, to: from + span };
}

/** The window scaled by `factor` (below 1 zooms in) around the moment `at`. */
export function zoomWin(w: Win, factor: number, at: number, extent: Win): Win {
  const from = at - (at - w.from) * factor;
  const to = at + (w.to - at) * factor;
  return clampWin({ from, to }, extent);
}

export function panWin(w: Win, share: number, extent: Win): Win {
  const shift = (w.to - w.from) * share;
  return clampWin({ from: w.from + shift, to: w.to + shift }, extent);
}

export function sameWin(a: Win, b: Win): boolean {
  return Math.abs(a.from - b.from) < 1000 && Math.abs(a.to - b.to) < 1000;
}

const STEPS = [
  5,
  10,
  15,
  30,
  60,
  120,
  180,
  360,
  720,
  1440,
  2 * 1440,
  7 * 1440,
  14 * 1440,
  30 * 1440,
].map((m) => m * 60_000);

/**
 * Round moments for the time axis: about `count` of them inside the window, on the plant's
 * own clock. A day mark stands at the plant's midnight, also across a summer-time change.
 */
export function timeTicks(w: Win, count = 6, timeZone = displayTimeZone()): number[] {
  const raw = (w.to - w.from) / count;
  const step = STEPS.find((s) => s >= raw) ?? STEPS.at(-1)!;
  const end = wallTime(w.to, timeZone);
  const out: number[] = [];
  for (let t = Math.ceil(wallTime(w.from, timeZone) / step) * step; t <= end; t += step) {
    const at = momentAt(t, timeZone);
    const skipped = wallTime(at, timeZone) !== t; // the hour that summer time leaves out
    if (!skipped && at >= w.from && at <= w.to && at > (out.at(-1) ?? -Infinity)) out.push(at);
  }
  return out;
}

/** The date at midnight, the time of day at any other mark. */
export function tickText(t: number): string {
  const date = new Date(t);
  const time = formatTime(date);
  return time === "00:00" ? formatDateTime(date).slice(0, 6) : time;
}

/** Marks and cursor text of a chart whose axis counts the time since a start ("1 h 30 min"). */
export const elapsedTicks = (w: Win, count: number) => timeTicks(w, count, "UTC");
export const elapsedText = (t: number) => (t ? formatDuration(t) : "Start");

/** The value of a series at `t`: the nearest point within `tolerance` ms, else null. */
export function valueAt(
  points: readonly [number, number | null][],
  t: number,
  tolerance: number,
): number | null {
  let lo = 0;
  let hi = points.length - 1;
  if (hi < 0) return null;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (points[mid]![0] < t) lo = mid + 1;
    else hi = mid;
  }
  let best = lo;
  if (lo > 0 && Math.abs(points[lo - 1]![0] - t) < Math.abs(points[lo]![0] - t)) best = lo - 1;
  const p = points[best]!;
  return Math.abs(p[0] - t) <= tolerance ? p[1] : null;
}

export function valueText(v: number | null, unit?: string): string {
  if (v === null) return "no value";
  const digits = Math.abs(v) >= 100 ? 0 : Math.abs(v) >= 1 ? 1 : 2;
  const text = v.toLocaleString("en-GB", { maximumFractionDigits: digits });
  return unit ? `${text} ${unit}` : text;
}

export interface ChartGroupState {
  extent: Win;
  window: Win;
  setWindow: (w: Win) => void;
  cursor: number | null;
  setCursor: (t: number | null) => void;
}

/** Charts inside one group share their window and their cursor. */
export const ChartGroupContext = createContext<ChartGroupState | null>(null);

export function useChartGroup(): ChartGroupState | null {
  return useContext(ChartGroupContext);
}

/** The window a moment after it stops changing, so zooming fetches data once it settles. */
export function useSettledWindow(w: Win, ms = 350): Win {
  const key = `${Math.round(w.from / 60_000)}:${Math.round(w.to / 60_000)}`;
  const [settled, setSettled] = useState({ key, w });
  useEffect(() => {
    if (settled.key === key) return;
    const id = setTimeout(() => setSettled({ key, w }), ms);
    return () => clearTimeout(id);
  }, [key, ms, settled.key, w]);
  return settled.w;
}

/** Shaded value zones for the Deviation Index from its warning and alert limits. */
export function diZones(warning: number, alert: number): Zone[] {
  return [
    { lo: 0, hi: warning, tone: "neutral", label: "Healthy" },
    { lo: warning, hi: alert, tone: "warning", label: "Watch" },
    { lo: alert, hi: Number.POSITIVE_INFINITY, tone: "danger", label: "Alert" },
  ];
}

/** The same zones on the Health Score (health = 100 × (1 − DI / (2 × alert limit))). */
export function healthZones(warning: number, alert: number): Zone[] {
  const atWarning = 100 * (1 - warning / (2 * alert));
  return [
    { lo: atWarning, hi: 100.001, tone: "neutral", label: "Healthy" },
    { lo: 50, hi: atWarning, tone: "warning", label: "Watch" },
    { lo: 0, hi: 50, tone: "danger", label: "Alert" },
  ];
}

/** The boundaries between the vibration zones A to D; null where none is given. */
export interface ZoneBounds {
  zone_ab?: number | null;
  zone_bc?: number | null;
  zone_cd?: number | null;
}

const bounds = (s: ZoneBounds) => [s.zone_ab ?? null, s.zone_bc ?? null, s.zone_cd ?? null];

export const hasZones = (s: ZoneBounds) => bounds(s).some((v) => v !== null);

/** The boundaries as limit lines: above B/C is a warning, above C/D an alert. Of those above
 * `highest`, the highest reading shown, only the next: the axis then keeps the detail of the
 * readings. */
export function zoneLimits(s: ZoneBounds, highest = Number.POSITIVE_INFINITY) {
  const next = bounds(s).find((v) => v !== null && v > highest) ?? Number.POSITIVE_INFINITY;
  return bounds(s).flatMap((value, i) =>
    value === null || value > next
      ? []
      : {
          value,
          cls: (["lz", "lw", "la"] as const)[i]!,
          label: `Zone limit ${["A/B", "B/C", "C/D"][i]}`,
        },
  );
}

/** The ranges between the boundaries, named "Zone B", or "A/B" without the one between. */
export function zoneRanges(s: ZoneBounds): Zone[] {
  const out: Zone[] = [];
  let first = 0;
  let lo = Number.NEGATIVE_INFINITY;
  const add = (last: number, hi: number) => {
    const letters = [..."ABCD"].slice(first, last + 1);
    out.push({
      lo,
      hi,
      tone: first === 3 ? "danger" : first === 2 ? "warning" : "neutral",
      label: letters.length > 1 ? letters.join("/") : `Zone ${letters[0]}`,
    });
    first = last + 1;
    lo = hi;
  };
  bounds(s).forEach((value, i) => value !== null && add(i, value));
  if (out.length) add(3, Number.POSITIVE_INFINITY);
  return out;
}

/** Points further apart than this many typical steps are not joined: the line breaks
 * and the gap is labelled "No data" instead of being drawn as a straight line. */
const GAP_STEPS = 5;
const MIN_GAP_MS = 5 * 60_000;

/** The gap above which two neighbouring points are not joined. */
export function gapThreshold(pts: readonly (readonly [number, number | null])[]): number {
  const steps: number[] = [];
  for (let i = 1; i < pts.length; i += 1) steps.push(pts[i]![0] - pts[i - 1]![0]);
  if (!steps.length) return Infinity;
  steps.sort((a, b) => a - b);
  const median = steps[Math.floor(steps.length / 2)]!;
  return Math.max(MIN_GAP_MS, GAP_STEPS * median);
}

/** Runs with no points longer than `threshold`, as [from, to]. */
export function dataGaps(
  pts: readonly (readonly [number, number | null])[],
  threshold: number,
): [number, number][] {
  const out: [number, number][] = [];
  for (let i = 1; i < pts.length; i += 1) {
    const a = pts[i - 1]![0];
    const b = pts[i]![0];
    if (b - a > threshold) out.push([a, b]);
  }
  return out;
}

/** The marker of maintenance: a cross, around the origin. */
export const CROSS = "M-2,-6h4v4h4v4h-4v4h-4v-4h-4v-4h4Z";
