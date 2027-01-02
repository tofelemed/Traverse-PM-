/**
 * Time-series chart drawn as SVG with the chart classes of tpm.css: lines, a dashed
 * prediction, an expected band, warning and alert limits, and hatched periods where the
 * model was not scoring normally.
 *
 * It is interactive: hovering shows every value at that moment with its limits and what
 * happened then; dragging across the plot zooms to that period, pinching or Ctrl + scroll
 * zooms around the pointer, and a double click resets. Events (alerts, cases, deployments)
 * are markers above the plot that open their record when clicked, and zones shade the value
 * ranges a reading falls in. Charts inside a ChartGroup share their window and cursor. From
 * the keyboard, the arrow keys move the cursor, + and − zoom, 0 resets, and "View data"
 * shows the numbers as a table.
 */
import {
  type KeyboardEvent,
  type PointerEvent,
  type ReactNode,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from "react";
import { useNavigate } from "react-router-dom";

import { formatDateTime, formatIso } from "../app/format";
import { lowerFirst } from "../app/words";
import {
  CROSS,
  type ChartEvent,
  EVENT_LABEL,
  type Win,
  type Zone,
  clampWin,
  dataGaps,
  elapsedText,
  elapsedTicks,
  gapThreshold,
  panWin,
  sameWin,
  tickText,
  timeTicks,
  useChartGroup,
  valueAt,
  valueText,
  zoomWin,
} from "./chartModel";
import { useWidth } from "./useWidth";

export type Pt = [number, number | null];

export interface Series {
  points: Pt[];
  // lw: a limit that changes over time; m1 to m4: machines side by side
  cls: "pv" | "pv1" | "est" | "s3" | "s4" | "lw" | "m1" | "m2" | "m3" | "m4";
  /** Shown in the hover details and the data table. */
  name?: string;
  unit?: string;
}

export interface Limit {
  value: number;
  cls: "lz" | "lw" | "la" | "thr";
  label?: string;
}

export interface ChartProps {
  from: number;
  to: number;
  series: Series[];
  band?: [number, number, number][];
  bandName?: string;
  limits?: Limit[];
  /** Periods drawn as a light tint with a strip along the bottom of the plot: "off" for
   * time not scored normally (the default), "envelope" for time scored outside the
   * training envelope. */
  hatched?: { from: number; to: number; reason?: string; kind?: "off" | "envelope" }[];
  /** Forecast cone: lower and upper bounds over time. */
  cone?: [number, number, number][];
  now?: number;
  yMin?: number;
  yMax?: number;
  yTitle?: string;
  /** The unit of the value axis, used when a series names none. */
  unit?: string;
  height?: number;
  label: string;
  onPick?: (t: number) => void;
  events?: ChartEvent[];
  zones?: Zone[];
  /** Bad data (NE 107 Failure): magenta ticks on the time axis, with the reason on hover. */
  faults?: { from: number; to: number; reason: string }[];
  /** Shaded periods of time, such as the training and validation periods of a model. */
  periods?: { from: number; to: number; label: string; cls: "train" | "hold" }[];
  /** Stands before the title: the zoom buttons of the group. */
  tools?: ReactNode;
  /** Zoom buttons on the chart itself; off by default inside a ChartGroup, which has its own. */
  toolbar?: boolean;
  /** The axis counts the time since a start: `from`, `to` and the points are milliseconds
   * after it. */
  elapsed?: boolean;
  children?: ReactNode;
}

const L_MIN = 48;
const LABEL_CHAR = 6.5; // width of a digit on the axis
const R0 = 14;
const R_ZONES = 56;
const B = 28;
const LANE = 18;
const MAX_TABLE_ROWS = 500;

const LIMIT_NAME: Record<Limit["cls"], string> = {
  lw: "Warning limit",
  la: "Alert limit",
  lz: "Limit",
  thr: "Threshold",
};

function niceStep(raw: number): number {
  const p = 10 ** Math.floor(Math.log10(raw));
  const f = raw / p;
  return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10) * p;
}

/** The values of the axis and their labels, with the decimals that their distance needs. */
function axisTicks(lo: number, hi: number, step: number): { value: number; label: string }[] {
  let decimals = 0;
  while (decimals < 9 && Math.abs(step - Number(step.toFixed(decimals))) > step / 1000)
    decimals += 1;
  return Array.from({ length: Math.floor((hi - lo) / step + 0.001) + 1 }, (_, i) => {
    const value = lo + i * step;
    const label = value.toFixed(decimals);
    return { value, label: Number(label) === 0 ? label.replace("-", "") : label };
  });
}

/** Points inside the window, plus one on each side so lines run to the edges. */
function visible<T extends [number, ...unknown[]]>(pts: readonly T[], w: Win): T[] {
  let a = 0;
  while (a < pts.length && pts[a]![0] < w.from) a += 1;
  let b = pts.length - 1;
  while (b >= 0 && pts[b]![0] > w.to) b -= 1;
  return pts.slice(Math.max(0, a - 1), Math.min(pts.length, b + 2));
}

/** The typical gap between points, so a hover between two samples still finds one. */
function spacing(pts: readonly Pt[]): number {
  if (pts.length < 2) return 3_600_000;
  return (pts.at(-1)![0] - pts[0]![0]) / (pts.length - 1);
}

function EventMark({ kind, x, y }: { kind: ChartEvent["kind"]; x: number; y: number }) {
  const c = `ev ev-${kind}`;
  switch (kind) {
    case "alert":
    case "warning":
      return <path className={c} d={`M${x},${y - 6}L${x + 6},${y + 5}L${x - 6},${y + 5}Z`} />;
    case "cleared":
      return <circle className={c} cx={x} cy={y} r={5} />;
    case "ack":
      return <circle className={c} cx={x} cy={y} r={3.5} />;
    case "case-open":
    case "case-closed":
      return <rect className={c} x={x - 5} y={y - 5} width={10} height={10} rx={2} />;
    case "deploy":
      return <path className={c} d={`M${x},${y - 6}L${x + 6},${y}L${x},${y + 6}L${x - 6},${y}Z`} />;
    case "maintenance":
      return <path className={c} d={CROSS} transform={`translate(${x},${y})`} />;
    default:
      return <circle className={c} cx={x} cy={y} r={4} />;
  }
}

export function Chart(props: ChartProps) {
  const id = useId();
  const navigate = useNavigate();
  const svgRef = useRef<SVGSVGElement>(null);
  const W = useWidth(svgRef, 1100);
  const group = useChartGroup();
  const H = props.height ?? 240;
  const events = useMemo(() => props.events ?? [], [props.events]);
  const T = events.length ? 8 + LANE : 8;
  const R = props.zones?.length ? R_ZONES : R0;
  const extent = useMemo(() => ({ from: props.from, to: props.to }), [props.from, props.to]);

  // The window: the group's when inside one, else the chart's own (reset with its extent).
  const [own, setOwn] = useState<{ extent: Win; window: Win }>({ extent, window: extent });
  const ownWindow = sameWin(own.extent, extent) ? own.window : extent;
  const win = group ? clampWin(group.window, extent) : ownWindow;
  const setWin = (w: Win) => {
    const next = clampWin(w, group ? group.extent : extent);
    if (group) group.setWindow(next);
    else setOwn({ extent, window: next });
  };
  const zoomed = !sameWin(win, group ? group.extent : extent);
  const [localCursor, setLocalCursor] = useState<number | null>(null);
  const cursor = group ? group.cursor : localCursor;
  const setCursor = group ? group.setCursor : setLocalCursor;
  const [hovering, setHovering] = useState(false);
  const [drag, setDrag] = useState<{ a: number; b: number } | null>(null);
  const [table, setTable] = useState(false);
  const [keyboard, setKeyboard] = useState(false);

  // The value axis fits what is in the window, so zooming in shows the detail.
  const inWindow = props.series.map((s) => visible(s.points, win));
  const values: number[] = [];
  inWindow.forEach((pts) => pts.forEach(([, v]) => v !== null && values.push(v)));
  if (props.band) visible(props.band, win).forEach(([, l, h]) => values.push(l, h));
  if (props.cone) visible(props.cone, win).forEach(([, l, h]) => values.push(l, h));
  props.limits?.forEach((l) => values.push(l.value));
  const dataLo = values.length ? Math.min(...values) : 0;
  const dataHi = values.length ? Math.max(...values) : 1;
  const rawLo = props.yMin ?? dataLo;
  const rawHi = props.yMax ?? dataHi;
  // A value that stands still gets an axis around it, no finer than a thousandth of it.
  const step = niceStep(Math.max(rawHi - rawLo, Math.abs(rawHi) / 1000, 1e-9) / 4);
  let lo = props.yMin ?? Math.floor(rawLo / step) * step;
  let hi = props.yMax ?? Math.ceil(rawHi / step) * step;
  if (hi <= lo) {
    if (props.yMin === undefined) lo -= step * 2;
    hi = lo + step * 4;
  }
  const ticks = axisTicks(lo, hi, step);
  const L = Math.max(L_MIN, 12 + LABEL_CHAR * Math.max(...ticks.map((t) => t.label.length)));
  const span = Math.max(1, win.to - win.from);
  const x = (t: number) => L + ((t - win.from) / span) * (W - L - R);
  const tAt = (px: number) => win.from + ((px - L) / (W - L - R)) * span;
  const y = (v: number) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
  const yClamp = (v: number) => Math.max(T, Math.min(H - B, y(v)));

  const path = (pts: Pt[], gap: number) => {
    let d = "";
    let pen = false;
    let last = -Infinity;
    for (const [t, v] of pts) {
      if (v === null || t - last > gap) pen = false;
      if (v === null) continue;
      d += `${pen ? "L" : "M"}${x(t).toFixed(1)},${y(v).toFixed(1)}`;
      pen = true;
      last = t;
    }
    return d;
  };
  const gaps = props.series.map((s) => gapThreshold(s.points));
  const empty = props.series.length > 0 && props.series.every((s) => !s.points.length);
  const noData: [number, number][] = empty
    ? [[win.from, win.to]]
    : props.series.length
      ? dataGaps(inWindow[0]!, gaps[0]!).filter(
          ([a, b]) => x(Math.min(b, win.to)) - x(Math.max(a, win.from)) > 70,
        )
      : [];
  const area = (pts: [number, number, number][]) => {
    const inside = visible(pts, win);
    if (inside.length < 2) return "";
    const top = inside.map(([t, , h]) => `${x(t).toFixed(1)},${y(h).toFixed(1)}`);
    const bottom = [...inside].reverse().map(([t, l]) => `${x(t).toFixed(1)},${y(l).toFixed(1)}`);
    return `M${top.join("L")}L${bottom.join("L")}Z`;
  };
  const xTicks = (props.elapsed ? elapsedTicks : timeTicks)(win, W > 1000 ? 8 : W > 500 ? 6 : 4);
  const momentText = (t: number) => (props.elapsed ? elapsedText(t) : formatDateTime(new Date(t)));
  const unitOf = (s: Series) => s.unit ?? props.unit;
  const nameOf = (s: Series, i: number) =>
    s.name ?? (s.cls === "est" ? "Predicted" : i === 0 ? props.yTitle || "Value" : "Value");

  // Pointer position in chart units.
  const toPx = (clientX: number) => {
    const box = svgRef.current?.getBoundingClientRect();
    if (!box || !box.width) return null;
    return ((clientX - box.left) / box.width) * W;
  };
  const inPlot = (px: number) => px >= L && px <= W - R;
  /** Event markers within a few pixels of the pointer. */
  const near = (t: number) => events.filter((e) => Math.abs(x(e.t) - x(t)) <= 7);

  // Ctrl + wheel (and a trackpad pinch) zooms around the pointer; a plain wheel scrolls the page.
  const wheelState = useRef({ win, setWin, tAt });
  useEffect(() => {
    wheelState.current = { win, setWin, tAt };
  });
  useEffect(() => {
    const el = svgRef.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      if (!e.ctrlKey && !e.metaKey) return;
      e.preventDefault();
      const box = el.getBoundingClientRect();
      const px = ((e.clientX - box.left) / box.width) * W;
      const s = wheelState.current;
      const at = s.tAt(Math.max(L, Math.min(W - R, px)));
      s.setWin(zoomWin(s.win, e.deltaY > 0 ? 1.25 : 0.8, at, group ? group.extent : extent));
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, [W, L, R, group, extent]);

  const onPointerDown = (e: PointerEvent<SVGSVGElement>) => {
    const px = toPx(e.clientX);
    if (px === null || !inPlot(px) || e.button !== 0) return;
    e.currentTarget.setPointerCapture?.(e.pointerId);
    setDrag({ a: px, b: px });
  };
  const onPointerMove = (e: PointerEvent<SVGSVGElement>) => {
    const px = toPx(e.clientX);
    if (px === null) return;
    setKeyboard(false);
    if (drag) setDrag({ ...drag, b: Math.max(L, Math.min(W - R, px)) });
    if (inPlot(px)) {
      setHovering(true);
      setCursor(tAt(px));
    } else {
      setHovering(false);
      setCursor(null);
    }
  };
  const onPointerUp = (e: PointerEvent<SVGSVGElement>) => {
    const d = drag;
    setDrag(null);
    if (!d) return;
    if (Math.abs(d.b - d.a) > 6) {
      const a = tAt(Math.min(d.a, d.b));
      const b = tAt(Math.max(d.a, d.b));
      setWin({ from: a, to: b });
      return;
    }
    const px = toPx(e.clientX);
    if (px === null) return;
    const t = tAt(px);
    const hit = near(t).find((ev) => ev.href);
    if (hit?.href) void navigate(hit.href);
    else props.onPick?.(t);
  };
  const onLeave = () => {
    setHovering(false);
    setCursor(null);
    setDrag(null);
  };

  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    const ext = group ? group.extent : extent;
    const stepT = span / 100;
    const at = cursor ?? (win.from + win.to) / 2;
    let handled = true;
    if (e.key === "ArrowRight" && e.shiftKey) setWin(panWin(win, 0.25, ext));
    else if (e.key === "ArrowLeft" && e.shiftKey) setWin(panWin(win, -0.25, ext));
    else if (e.key === "ArrowRight") setCursor(Math.min(win.to, at + stepT));
    else if (e.key === "ArrowLeft") setCursor(Math.max(win.from, at - stepT));
    else if (e.key === "Home") setCursor(win.from);
    else if (e.key === "End") setCursor(win.to);
    else if (e.key === "+" || e.key === "=") setWin(zoomWin(win, 0.5, at, ext));
    else if (e.key === "-" || e.key === "_") setWin(zoomWin(win, 2, at, ext));
    else if (e.key === "0") setWin(ext);
    else if (e.key === "Escape") setCursor(null);
    else handled = false;
    if (handled) {
      e.preventDefault();
      setKeyboard(true);
    }
  };

  // What the cursor is over, for the hover card and the screen-reader readout.
  const showCursor = cursor !== null && cursor >= win.from && cursor <= win.to;
  const details = (() => {
    if (!showCursor || cursor === null) return null;
    const rows = props.series.map((s, i) => {
      const v = valueAt(s.points, cursor, spacing(s.points) * 1.5);
      return { name: nameOf(s, i), text: valueText(v, unitOf(s)), value: v, cls: s.cls };
    });
    const first = rows.find((r) => r.value !== null)?.value ?? null;
    const rangeAt = (pts: [number, number, number][] | undefined, name: string) => {
      if (!pts?.length) return null;
      const step = (pts.at(-1)![0] - pts[0]![0]) / Math.max(1, pts.length - 1);
      if (cursor < pts[0]![0] - step || cursor > pts.at(-1)![0] + step) return null;
      const at = pts.reduce((best, p) =>
        Math.abs(p[0] - cursor) < Math.abs(best[0] - cursor) ? p : best,
      );
      return `${name}: ${valueText(at[1])} to ${valueText(at[2], props.unit)}`;
    };
    const bandRow =
      rangeAt(props.band, props.bandName ?? "Expected band") ?? rangeAt(props.cone, "Likely range");
    const zone =
      first === null ? null : (props.zones ?? []).find((z) => first >= z.lo && first < z.hi);
    const limits = (props.limits ?? [])
      .filter(() => first !== null)
      .map((l) => {
        const gap = l.value - (first ?? 0);
        const name = l.label ?? LIMIT_NAME[l.cls];
        return gap > 0
          ? `${valueText(gap, props.unit)} below the ${lowerFirst(name)}`
          : `${valueText(-gap, props.unit)} above the ${lowerFirst(name)}`;
      });
    const hatch = (props.hatched ?? []).find((h) => cursor >= h.from && cursor <= h.to);
    const period = (props.periods ?? []).find((p) => cursor >= p.from && cursor <= p.to);
    const fault = (props.faults ?? []).find((f) => cursor >= f.from && cursor <= f.to);
    const tol = Math.max(span / 80, 60_000);
    const happened = events.filter((e) => Math.abs(e.t - cursor) <= tol);
    const ongoing = events.filter(
      (e) => e.until !== undefined && cursor > e.t + tol && cursor <= e.until,
    );
    return { rows, bandRow, zone, limits, hatch, period, fault, happened, ongoing };
  })();

  const readout =
    details && cursor !== null
      ? [
          momentText(cursor),
          ...details.rows.map((r) => `${r.name} ${r.text}`),
          details.zone ? details.zone.label : "",
          details.period ? details.period.label : "",
          details.hatch ? (details.hatch.reason ?? "Not scored normally") : "",
          details.fault ? `Bad data: ${details.fault.reason}` : "",
          ...details.happened.map((e) => `${EVENT_LABEL[e.kind]}: ${e.title}`),
        ]
          .filter(Boolean)
          .join(", ")
      : "";

  const tipLeft = cursor !== null ? (x(cursor) / W) * 100 : 0;
  const tableRows = useMemo(() => {
    if (!table) return [];
    const base = props.series[0]?.points.filter(([t]) => t >= win.from && t <= win.to) ?? [];
    const every = Math.max(1, Math.ceil(base.length / MAX_TABLE_ROWS));
    return base.filter((_, i) => i % every === 0);
  }, [table, props.series, win.from, win.to]);

  const hint =
    "Drag across the chart to zoom in; pinch or Ctrl + scroll zooms; double-click resets";
  const toolbar = props.toolbar ?? !group;

  return (
    <div className="ichart">
      <span id={`${id}-hint`} className="sr">
        Arrow keys move the cursor, Shift and the arrow keys move the window, plus and minus zoom,
        zero resets. {hint}.
      </span>
      <div className="ichart-head">
        {props.tools}
        <span className="ichart-title">{props.yTitle}</span>
        <div className="ichart-tools">
          {toolbar && (
            <>
              <button
                type="button"
                className="ichart-btn"
                aria-label="Zoom in"
                title="Zoom in"
                onClick={() =>
                  setWin(zoomWin(win, 0.5, (win.from + win.to) / 2, group ? group.extent : extent))
                }
              >
                +
              </button>
              <button
                type="button"
                className="ichart-btn"
                aria-label="Zoom out"
                title="Zoom out"
                onClick={() =>
                  setWin(zoomWin(win, 2, (win.from + win.to) / 2, group ? group.extent : extent))
                }
              >
                −
              </button>
              <button
                type="button"
                className="ichart-btn"
                aria-label="Reset zoom"
                title="Reset zoom"
                disabled={!zoomed}
                onClick={() => setWin(group ? group.extent : extent)}
              >
                ⤢
              </button>
            </>
          )}
          <button
            type="button"
            className="ichart-btn ichart-text"
            aria-expanded={table}
            onClick={() => setTable(!table)}
          >
            {table ? "Hide data" : "View data"}
          </button>
        </div>
      </div>
      <div
        className="ichart-plot"
        role="slider"
        aria-roledescription="chart cursor"
        aria-label={`${props.label}: interactive chart`}
        aria-describedby={`${id}-hint`}
        aria-valuemin={Math.round(win.from)}
        aria-valuemax={Math.round(win.to)}
        aria-valuenow={Math.round(cursor ?? win.from)}
        aria-valuetext={readout || "No cursor; press an arrow key"}
        tabIndex={0}
        onKeyDown={onKey}
        onBlur={() => setKeyboard(false)}
      >
        <svg
          ref={svgRef}
          className="chart"
          viewBox={`0 0 ${W} ${H}`}
          height={H}
          role="img"
          aria-label={props.label}
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={onPointerUp}
          onPointerLeave={onLeave}
          onDoubleClick={() => setWin(group ? group.extent : extent)}
          style={{ cursor: drag ? "col-resize" : "crosshair", touchAction: "pan-y" }}
        >
          <defs>
            <clipPath id={`${id}-c`}>
              <rect x={L} y={T - 1} width={Math.max(0, W - L - R)} height={H - T - B + 2} />
            </clipPath>
          </defs>
          {(props.zones ?? []).map((z, i) => {
            const top = yClamp(Math.min(z.hi, hi));
            const bottom = yClamp(Math.max(z.lo, lo));
            if (bottom - top < 1) return null;
            return (
              <g key={`z${i}`}>
                <rect
                  className={`zone zone-${z.tone}`}
                  x={L}
                  y={top}
                  width={Math.max(0, W - L - R)}
                  height={bottom - top}
                />
                {bottom - top > 10 && (
                  <text
                    className={`zone-t zone-t-${z.tone}`}
                    x={W - R + 6}
                    y={(top + bottom) / 2 + 4}
                  >
                    {z.label}
                  </text>
                )}
              </g>
            );
          })}
          {ticks.map(({ value: v, label }, i) => (
            <g key={i}>
              <line className={i === 0 ? "ax" : "g"} x1={L} x2={W - R} y1={y(v)} y2={y(v)} />
              <text className="tick" x={L - 6} y={y(v) + 4} textAnchor="end">
                {label}
              </text>
            </g>
          ))}
          <g clipPath={`url(#${id}-c)`}>
            {props.periods?.map((p, i) => {
              const a = Math.max(win.from, p.from);
              const b = Math.min(win.to, p.to);
              if (b <= a) return null;
              return (
                <rect
                  key={`p${i}`}
                  className={p.cls}
                  x={x(a)}
                  y={T}
                  width={Math.max(2, x(b) - x(a))}
                  height={H - T - B}
                />
              );
            })}
            {props.hatched?.map((h, i) => {
              const a = Math.max(win.from, h.from);
              const b = Math.min(win.to, h.to);
              if (b <= a) return null;
              const kind = h.kind ?? "off";
              return (
                <g key={`h${i}`}>
                  <rect
                    className={`st st-${kind}`}
                    x={x(a)}
                    y={T}
                    width={Math.max(2, x(b) - x(a))}
                    height={H - T - B}
                  />
                  <rect
                    className={`rb rb-${kind}`}
                    x={x(a)}
                    y={H - B - 4}
                    width={Math.max(2, x(b) - x(a))}
                    height={4}
                  />
                </g>
              );
            })}
            {noData.map(([a, b], i) => {
              const from = x(Math.max(win.from, a));
              const to = x(Math.min(win.to, b));
              return (
                <text
                  key={`nd${i}`}
                  className="nodata"
                  x={(from + to) / 2}
                  y={T + 14}
                  textAnchor="middle"
                >
                  No data
                </text>
              );
            })}
            {props.band && <path className="band" d={area(props.band)} opacity={0.8} />}
            {props.cone && <path className="cone" d={area(props.cone)} />}
            {props.limits?.map((l, i) =>
              l.value >= lo && l.value <= hi ? (
                <line key={i} className={l.cls} x1={L} x2={W - R} y1={y(l.value)} y2={y(l.value)} />
              ) : null,
            )}
            {events.map((e, i) =>
              e.t >= win.from && e.t <= win.to ? (
                <line
                  key={`el${i}`}
                  className={`ev-line ev-line-${e.kind}`}
                  x1={x(e.t)}
                  x2={x(e.t)}
                  y1={T}
                  y2={H - B}
                />
              ) : null,
            )}
            {props.now !== undefined && props.now > win.from && props.now < win.to && (
              <line className="now" x1={x(props.now)} x2={x(props.now)} y1={T} y2={H - B} />
            )}
            {props.series.map((s, i) => (
              <path key={i} className={s.cls} d={path(inWindow[i]!, gaps[i]!)} />
            ))}
          </g>
          {events.length > 0 && (
            <g aria-hidden="true">
              <line className="g" x1={L} x2={W - R} y1={T - 2} y2={T - 2} />
              {events.map((e, i) => {
                if (e.until === undefined) return null;
                const a = Math.max(win.from, e.t);
                const b = Math.min(win.to, e.until);
                if (b <= a) return null;
                return (
                  <rect
                    key={`eb${i}`}
                    className={`ev-span ev-span-${e.kind}`}
                    x={x(a)}
                    y={T - LANE / 2 - 2}
                    width={Math.max(2, x(b) - x(a))}
                    height={4}
                    rx={2}
                  />
                );
              })}
              {events.map((e, i) =>
                e.t >= win.from && e.t <= win.to ? (
                  <EventMark key={`em${i}`} kind={e.kind} x={x(e.t)} y={T - LANE / 2} />
                ) : null,
              )}
            </g>
          )}
          {showCursor && cursor !== null && (
            <g aria-hidden="true">
              <line className="cursor" x1={x(cursor)} x2={x(cursor)} y1={T} y2={H - B} />
              {details?.rows.map((r, i) =>
                r.value === null || r.value < lo || r.value > hi ? null : (
                  <circle
                    key={i}
                    className={`dot dot-${r.cls}`}
                    cx={x(cursor)}
                    cy={y(r.value)}
                    r={3.5}
                  />
                ),
              )}
            </g>
          )}
          {drag && Math.abs(drag.b - drag.a) > 2 && (
            <rect
              className="sel"
              x={Math.min(drag.a, drag.b)}
              y={T}
              width={Math.abs(drag.b - drag.a)}
              height={H - T - B}
            />
          )}
          {props.faults?.map((f, i) => {
            const a = Math.max(win.from, f.from);
            const b = Math.min(win.to, f.to);
            if (b < a) return null;
            return (
              <rect
                key={`f${i}`}
                className="fault"
                x={x(a) - 1}
                y={H - B - 3}
                width={Math.max(2, x(b) - x(a))}
                height={6}
              />
            );
          })}
          {xTicks.map((t) => (
            <text key={t} x={x(t)} y={H - 8} textAnchor="middle">
              {props.elapsed ? elapsedText(t) : tickText(t)}
            </text>
          ))}
          {props.children}
        </svg>
      </div>
      {details && cursor !== null && (hovering || keyboard) && !drag && (
        <div
          className={`ichart-tip${tipLeft > 60 ? " left" : ""}`}
          style={{ left: `${tipLeft}%` }}
          aria-hidden="true"
        >
          <div className="ichart-tip-t">{momentText(cursor)}</div>
          {(details.rows.some((r) => r.value !== null)
            ? details.rows.filter((r) => r.value !== null)
            : details.rows
          ).map((r, i) => (
            <div key={i} className="ichart-tip-r">
              <i className={`k k-${r.cls}`} />
              <span>{r.name}</span>
              <b>{r.text}</b>
            </div>
          ))}
          {details.bandRow && <div className="ichart-tip-m">{details.bandRow}</div>}
          {details.zone && (
            <div className={`ichart-tip-z z-${details.zone.tone}`}>{details.zone.label}</div>
          )}
          {details.limits.map((l) => (
            <div key={l} className="ichart-tip-m">
              {l}
            </div>
          ))}
          {details.period && <div className="ichart-tip-m">{details.period.label}</div>}
          {details.fault && (
            <div className="ichart-tip-z z-fault">Bad data: {details.fault.reason}</div>
          )}
          {details.hatch && (
            <div className="ichart-tip-m">{details.hatch.reason ?? "Not scored normally"}</div>
          )}
          {details.ongoing.map((e, i) => (
            <div key={`o${i}`} className="ichart-tip-m">
              {e.kind === "alert" || e.kind === "warning"
                ? `${e.kind === "alert" ? "Alert" : "Warning"} active: ${e.title}`
                : e.title}
            </div>
          ))}
          {details.happened.map((e, i) => (
            <div key={i} className="ichart-tip-e">
              <b>{EVENT_LABEL[e.kind]}</b> {e.title}
              {e.detail && <div className="ichart-tip-m">{e.detail}</div>}
              {e.href && <div className="ichart-tip-m">Click to open</div>}
            </div>
          ))}
        </div>
      )}
      {table && (
        <div className="tw" style={{ maxHeight: 260, overflow: "auto", marginTop: 8 }}>
          <table className="tb">
            <caption className="cap">{props.label}</caption>
            <thead>
              <tr>
                <th scope="col">{props.elapsed ? "Since the start" : "Time"}</th>
                {props.series.map((s, i) => (
                  <th key={i} scope="col" className="num">
                    {nameOf(s, i)}
                    {unitOf(s) ? ` (${unitOf(s)})` : ""}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {tableRows.map(([t]) => (
                <tr key={t}>
                  <td title={props.elapsed ? undefined : formatIso(new Date(t))}>
                    {momentText(t)}
                  </td>
                  {props.series.map((s, i) => (
                    <td key={i} className="num">
                      {valueText(valueAt(s.points, t, spacing(s.points) / 2))}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

export function Legend({ items }: { items: { cls?: string; label: string }[] }) {
  return (
    <div className="lg">
      {items.map((i) => (
        <span key={i.label}>
          <i className={i.cls} />
          {i.label}
        </span>
      ))}
    </div>
  );
}
