/**
 * Charts that belong together (the Deviation Index and health of one equipment, its sensor
 * trends) share one time window and one cursor: zooming one zooms them all, and hovering one
 * shows the same moment on every chart. The group's controls pick the period, zoom and move
 * the window; the overview strip shows where the window sits in the whole period; the event
 * list says in words what happened in the window.
 */
import { type PointerEvent, type ReactNode, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";

import { formatDateTime } from "../app/format";
import {
  gapThreshold,
  type ChartEvent,
  ChartGroupContext,
  type ChartGroupState,
  EVENT_LABEL,
  type Win,
  clampWin,
  panWin,
  sameWin,
  tickText,
  timeTicks,
  zoomWin,
} from "./chartModel";

/**
 * The window after the period changes. A period of the same length that moved (a preset
 * sliding with the clock) keeps the zoom: an unzoomed window follows the period, a zoomed
 * one stays where it was. A period of another length (a new choice) resets the zoom.
 */
function followWindow(state: { extent: Win; window: Win }, extent: Win): Win {
  if (sameWin(state.extent, extent)) return state.window;
  const sameLength =
    Math.abs(state.extent.to - state.extent.from - (extent.to - extent.from)) < 1000;
  if (!sameLength || sameWin(state.window, state.extent)) return extent;
  return clampWin(state.window, extent);
}

export function ChartGroup({
  from,
  to,
  children,
}: {
  from: number;
  to: number;
  children: ReactNode;
}) {
  const extent = useMemo(() => ({ from, to }), [from, to]);
  const [state, setState] = useState<{ extent: Win; window: Win }>({ extent, window: extent });
  const [cursor, setCursor] = useState<number | null>(null);
  const window = followWindow(state, extent);
  const value = useMemo<ChartGroupState>(
    () => ({
      extent,
      window,
      setWindow: (w) => setState({ extent, window: clampWin(w, extent) }),
      cursor,
      setCursor,
    }),
    [extent, window, cursor],
  );
  return <ChartGroupContext.Provider value={value}>{children}</ChartGroupContext.Provider>;
}

/** The zoom buttons of a group; the period itself is the page's time range. */
export function ChartControls({ group }: { group: ChartGroupState }) {
  const { extent, window, setWindow } = group;
  const zoomed = !sameWin(window, extent);
  const mid = (window.from + window.to) / 2;
  return (
    <div className="chart-controls" role="toolbar" aria-label="Chart zoom">
      <div className="chart-zoom" role="group" aria-label="Zoom">
        <button
          type="button"
          className="ichart-btn"
          aria-label="Move earlier"
          title="Move earlier"
          disabled={!zoomed || window.from <= extent.from + 1000}
          onClick={() => setWindow(panWin(window, -0.5, extent))}
        >
          ‹
        </button>
        <button
          type="button"
          className="ichart-btn"
          aria-label="Zoom in"
          title="Zoom in"
          onClick={() => setWindow(zoomWin(window, 0.5, mid, extent))}
        >
          +
        </button>
        <button
          type="button"
          className="ichart-btn"
          aria-label="Zoom out"
          title="Zoom out"
          disabled={!zoomed}
          onClick={() => setWindow(zoomWin(window, 2, mid, extent))}
        >
          −
        </button>
        <button
          type="button"
          className="ichart-btn"
          aria-label="Move later"
          title="Move later"
          disabled={!zoomed || window.to >= extent.to - 1000}
          onClick={() => setWindow(panWin(window, 0.5, extent))}
        >
          ›
        </button>
        <button
          type="button"
          className="ichart-btn ichart-text"
          disabled={!zoomed}
          onClick={() => setWindow(extent)}
        >
          Reset zoom
        </button>
      </div>
      <span className="meta chart-hint">
        {zoomed
          ? `Showing ${formatDateTime(new Date(window.from))} to ${formatDateTime(new Date(window.to))}`
          : "Drag across a chart to zoom in"}
      </span>
    </div>
  );
}

/**
 * The whole period as a thin strip with the zoomed window as a box: drag the box to move
 * it, drag its edges to resize it, click elsewhere to centre the window there.
 */
export function ChartOverview({
  group,
  points,
  events = [],
  label = "Whole period",
}: {
  group: ChartGroupState;
  points: [number, number | null][];
  events?: ChartEvent[];
  label?: string;
}) {
  const { extent, window, setWindow } = group;
  const W = 1180; // about the width it is shown at, so that its text keeps its size
  const H = 52;
  const span = Math.max(1, extent.to - extent.from);
  const x = (t: number) => ((t - extent.from) / span) * W;
  const tAt = (px: number) => extent.from + (px / W) * span;
  const vals = points.map(([, v]) => v).filter((v): v is number => v !== null);
  const lo = vals.length ? Math.min(...vals) : 0;
  const hi = vals.length ? Math.max(...vals) : 1;
  const y = (v: number) => 6 + (1 - (v - lo) / (hi - lo || 1)) * (H - 20);
  const gap = gapThreshold(points);
  let d = "";
  let pen = false;
  let last = -Infinity;
  for (const [t, v] of points) {
    if (v === null || t - last > gap) pen = false;
    if (v === null) continue;
    d += `${pen ? "L" : "M"}${x(t).toFixed(1)},${y(v).toFixed(1)}`;
    pen = true;
    last = t;
  }
  const svg = useRef<SVGSVGElement>(null);
  const [drag, setDrag] = useState<{ mode: "move" | "a" | "b"; start: number; win: Win } | null>(
    null,
  );
  const toPx = (clientX: number) => {
    const box = svg.current?.getBoundingClientRect();
    return box && box.width ? ((clientX - box.left) / box.width) * W : 0;
  };
  const down = (e: PointerEvent<SVGSVGElement>) => {
    const px = toPx(e.clientX);
    const a = x(window.from);
    const b = x(window.to);
    e.currentTarget.setPointerCapture?.(e.pointerId);
    if (Math.abs(px - a) < 6) setDrag({ mode: "a", start: px, win: window });
    else if (Math.abs(px - b) < 6) setDrag({ mode: "b", start: px, win: window });
    else if (px > a && px < b) setDrag({ mode: "move", start: px, win: window });
    else {
      const half = (window.to - window.from) / 2;
      const t = tAt(px);
      setWindow({ from: t - half, to: t + half });
    }
  };
  const move = (e: PointerEvent<SVGSVGElement>) => {
    if (!drag) return;
    const dt = ((toPx(e.clientX) - drag.start) / W) * span;
    if (drag.mode === "move") setWindow({ from: drag.win.from + dt, to: drag.win.to + dt });
    else if (drag.mode === "a")
      setWindow({ from: Math.min(drag.win.from + dt, drag.win.to - 30 * 60_000), to: drag.win.to });
    else
      setWindow({
        from: drag.win.from,
        to: Math.max(drag.win.to + dt, drag.win.from + 30 * 60_000),
      });
  };
  const ticks = timeTicks(extent, 6);
  return (
    <div className="chart-overview">
      <svg
        ref={svg}
        className="chart"
        viewBox={`0 0 ${W} ${H}`}
        role="img"
        aria-label={`${label}, from ${formatDateTime(new Date(extent.from))} to ${formatDateTime(new Date(extent.to))}; the box is the period shown above`}
        onPointerDown={down}
        onPointerMove={move}
        onPointerUp={() => setDrag(null)}
        style={{ cursor: drag ? "grabbing" : "pointer", touchAction: "none" }}
      >
        <rect className="ov-bg" x={0} y={2} width={W} height={H - 16} rx={4} />
        <path className="pv1" d={d} />
        {events
          .filter((e) => e.kind === "alert" || e.kind === "warning")
          .map((e, i) => (
            <line
              key={i}
              className={`ev-line ev-line-${e.kind}`}
              x1={x(e.t)}
              x2={x(e.t)}
              y1={2}
              y2={H - 14}
            />
          ))}
        <rect
          className="ov-shade"
          x={0}
          y={2}
          width={Math.max(0, x(window.from))}
          height={H - 16}
        />
        <rect
          className="ov-shade"
          x={x(window.to)}
          y={2}
          width={Math.max(0, W - x(window.to))}
          height={H - 16}
        />
        <rect
          className="ov-win"
          x={x(window.from)}
          y={2}
          width={Math.max(3, x(window.to) - x(window.from))}
          height={H - 16}
          rx={3}
        />
        <rect className="ov-h" x={x(window.from) - 2} y={10} width={4} height={H - 32} rx={2} />
        <rect className="ov-h" x={x(window.to) - 2} y={10} width={4} height={H - 32} rx={2} />
        {ticks.map((t) => (
          <text key={t} x={x(t)} y={H - 2} textAnchor="middle" style={{ fontSize: 10 }}>
            {tickText(t, extent)}
          </text>
        ))}
      </svg>
    </div>
  );
}

/** What happened in the window, in words, with links to the records. */
export function EventList({ group, events }: { group: ChartGroupState; events: ChartEvent[] }) {
  const shown = events
    .filter((e) => e.t >= group.window.from && e.t <= group.window.to)
    .sort((a, b) => b.t - a.t);
  return (
    <details className="chart-events">
      <summary>
        What happened in this period{" "}
        <span className="meta">
          ({shown.length} event{shown.length === 1 ? "" : "s"})
        </span>
      </summary>
      {shown.length === 0 ? (
        <p className="sec s13">No alerts, cases or model changes in this period.</p>
      ) : (
        <ul>
          {shown.map((e, i) => (
            <li key={i}>
              <svg className="chart ev-key" viewBox="-7 -7 14 14" aria-hidden="true">
                <EventKey kind={e.kind} />
              </svg>
              <span className="meta" style={{ width: 92 }}>
                {formatDateTime(new Date(e.t))}
              </span>
              <span>
                <b>{EVENT_LABEL[e.kind]}</b> {e.href ? <Link to={e.href}>{e.title}</Link> : e.title}
                {e.detail && <span className="sec"> · {e.detail}</span>}
              </span>
            </li>
          ))}
        </ul>
      )}
    </details>
  );
}

function EventKey({ kind }: { kind: ChartEvent["kind"] }) {
  const c = `ev ev-${kind}`;
  if (kind === "alert" || kind === "warning") return <path className={c} d="M0,-6L6,5L-6,5Z" />;
  if (kind === "case-open" || kind === "case-closed")
    return <rect className={c} x={-5} y={-5} width={10} height={10} rx={2} />;
  if (kind === "deploy") return <path className={c} d="M0,-6L6,0L0,6L-6,0Z" />;
  return <circle className={c} r={kind === "ack" ? 3.5 : 5} />;
}

/** The legend of the event markers, for the kinds present. */
export function EventLegend({ events }: { events: ChartEvent[] }) {
  const kinds = [...new Set(events.map((e) => e.kind))];
  if (!kinds.length) return null;
  return (
    <div className="lg">
      {kinds.map((k) => (
        <span key={k}>
          <svg className="chart ev-key" viewBox="-7 -7 14 14" aria-hidden="true">
            <EventKey kind={k} />
          </svg>
          {EVENT_LABEL[k]}
        </span>
      ))}
    </div>
  );
}
