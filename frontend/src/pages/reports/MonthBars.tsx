import { useRef, useState } from "react";

import { useWidth } from "../../components/useWidth";
import { axisTop, monthText } from "./reportsModel";

const TOP = 14;
const BASE = 134;
const LEFT = 36;

export interface MonthValue {
  month: string;
  value: number | null;
  /** The value as text, with what it rests on. */
  detail: string;
}

/** One figure per month as columns; a month without a figure is left empty. */
export function MonthBars({
  title,
  unit,
  points,
  aim,
  whole = false,
}: {
  title: string;
  unit: string;
  points: MonthValue[];
  aim?: { value: number; label: string };
  whole?: boolean;
}) {
  const svg = useRef<SVGSVGElement>(null);
  const W = useWidth(svg, 1100);
  const [over, setOver] = useState<number | null>(null);
  const top = axisTop(
    points.map((p) => p.value),
    aim?.value ?? (whole ? 2 : 1),
  );
  const slot = (W - LEFT) / Math.max(points.length, 1);
  const y = (v: number) => BASE - (v / top) * (BASE - TOP);
  const last = points.length - 1;
  const shown = points[over ?? last];
  const tick = (v: number) => v.toLocaleString("en-GB", { maximumFractionDigits: 2 });
  return (
    <figure style={{ margin: 0, minWidth: 0 }}>
      <figcaption>
        <b className="s13">{title}</b> <span className="meta">{unit}</span>
        {shown && (
          <span className="s13" style={{ float: "right" }}>
            <span className="sec">{monthText(shown.month)}:</span>{" "}
            <span className="num">{shown.detail}</span>
          </span>
        )}
      </figcaption>
      <svg
        ref={svg}
        className="chart"
        height={156}
        viewBox={`0 0 ${W} 156`}
        role="img"
        aria-label={`${title} by month. ${points.map((p) => `${monthText(p.month)}: ${p.detail}`).join("; ")}`}
        onPointerLeave={() => setOver(null)}
      >
        {[top, top / 2].map((v) => (
          <g key={v}>
            <line className="g" x1={LEFT} x2={W} y1={y(v)} y2={y(v)} />
            <text x={LEFT - 6} y={y(v) + 4} textAnchor="end">
              {tick(v)}
            </text>
          </g>
        ))}
        <line className="ax" x1={LEFT} x2={W} y1={BASE} y2={BASE} />
        <text x={LEFT - 6} y={BASE + 4} textAnchor="end">
          0
        </text>
        {points.map((p, i) => {
          const x = LEFT + i * slot;
          const w = Math.min(40, slot - 4);
          const h = p.value === null ? 0 : BASE - y(p.value);
          const r = Math.min(4, h);
          const at = x + (slot - w) / 2;
          return (
            <g key={p.month} onPointerEnter={() => setOver(i)}>
              <rect x={x} y={TOP} width={slot} height={BASE - TOP + 20} fill="transparent" />
              {h > 0 && (
                <path
                  className="bar"
                  opacity={over === null || over === i ? 1 : 0.5}
                  d={`M${at} ${BASE}v${-(h - r)}q0 ${-r} ${r} ${-r}h${w - 2 * r}q${r} 0 ${r} ${r}v${h - r}z`}
                />
              )}
              {(W > 700 || (last - i) % 2 === 0) && (
                <text x={x + slot / 2} y={BASE + 18} textAnchor="middle">
                  {monthText(p.month, true)}
                </text>
              )}
            </g>
          );
        })}
        {aim && (
          <>
            <line className="aim" x1={LEFT} x2={W} y1={y(aim.value)} y2={y(aim.value)} />
            <text x={W} y={y(aim.value) - 4} textAnchor="end">
              {aim.label}
            </text>
          </>
        )}
      </svg>
    </figure>
  );
}
