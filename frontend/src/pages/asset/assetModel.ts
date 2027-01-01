/** Pure helpers behind the equipment page (SCR-03). */

import type { Alert, ModelDetail, ModelHealth, StatusPeriod, Trend } from "../../api/types";
import { BANDS } from "../../components/status";
import type { Point, TrendData } from "../../components/trendOptions";

/** "TI-1012 DE bearing temp." from source name K101.TI1012.PV and its description. */
export function sensorLabel(sensor: { source_name: string; description: string }): string {
  const tag = sensor.source_name.replace(/^[^.]+\./, "").replace(/\.PV$/, "");
  const pretty = tag.replace(/^([A-Z]+)(\d)/, "$1-$2");
  if (!sensor.description) return pretty;
  const description = sensor.description.replace(new RegExp(`^${pretty}\\s*`), "");
  return `${pretty} ${description}`;
}

/**
 * A downsampled series as a line (PDS §3.4 density): raw cycles as they are; buckets as
 * their minimum then maximum, so a spike inside a bucket still shows.
 */
export function linePoints(trend: Trend, series: string): Point[] {
  const lo = trend.min[series] ?? [];
  const hi = trend.max[series] ?? [];
  const points: Point[] = [];
  trend.ts.forEach((ts, i) => {
    const t = Date.parse(ts);
    if (trend.raw || trend.bucket_s === null) {
      points.push([t, hi[i] ?? null]);
      return;
    }
    const half = (trend.bucket_s * 1000) / 2;
    const low = lo[i] ?? null;
    const high = hi[i] ?? null;
    points.push([t, low], [t + half, high]);
  });
  return points;
}

/** Shaded columns: when the model was not scoring normally, with the reason on hover. */
export function excludedPeriods(
  periods: readonly StatusPeriod[],
  runtime: ModelDetail["runtime"],
  rangeEnd: number,
): NonNullable<TrendData["excluded"]> {
  const out = periods.map((p) => ({
    from: Date.parse(p.start),
    to: Math.max(Date.parse(p.end), Date.parse(p.start) + 60_000),
    reason: p.reason ? `${p.status}: ${p.reason}` : p.status,
  }));
  // Paused or out of service: everything since then is greyed (PDS §4.3 states).
  if (runtime && (runtime.status === "Paused" || runtime.status === "Out of service")) {
    out.push({ from: Date.parse(runtime.since), to: rangeEnd, reason: runtime.status });
  }
  return out;
}

export function needsAck(alert: Alert): boolean {
  return alert.state === "Active-Unacknowledged" || alert.state === "RTN-Unacknowledged";
}

/** Until when the equipment settles after a start, if that is why it is not scored. */
export function settlingOf(node: { models: ModelHealth[] }): string | null {
  return worstModel(node.models)?.settling_until ?? null;
}

/** Of an equipment's models, the one to look at first: the worst band, then lowest health. */
export function worstModel(models: readonly ModelHealth[]): ModelHealth | undefined {
  return [...models].sort(
    (a, b) =>
      BANDS.indexOf(a.band) - BANDS.indexOf(b.band) || (a.health ?? 101) - (b.health ?? 101),
  )[0];
}
