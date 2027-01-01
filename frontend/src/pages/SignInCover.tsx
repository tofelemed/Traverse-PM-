import type { ReactNode } from "react";

/**
 * The picture on the left of the sign-in page: a compressor seen from its end, with the plant
 * behind it, and what the platform makes of its signals. Decoration only, so it is hidden from
 * screen readers. art/plant.py draws the scene; the stylesheet picks day or night.
 */

// Places in the picture's own 1000 by 1000. The pane crops it, so the cards keep clear of its
// edges.
const MACHINE = { x: 500, y: 685, ring: 192 };
const CARD = { x: 124, y: 112, width: 262, height: 132 };
const PLOT = { left: 16, right: 246, top: 42, bottom: 116 };
const LIMIT = 58;

const path = (points: [number, number][]) =>
  points.map(([x, y], i) => `${i ? "L" : "M"}${x.toFixed(1)} ${y.toFixed(1)}`).join("");

/** A healthy signal: the measured value keeps to the expected one. */
const across = (value: (i: number) => number) =>
  path(
    Array.from({ length: 49 }, (_, i) => [
      PLOT.left + (i / 48) * (PLOT.right - PLOT.left),
      value(i),
    ]),
  );
const usual = (i: number) => 80 + Math.sin(i * 0.3) * 15;
const measured = (i: number) => usual(i) + Math.sin(i * 2.3) * 3 + Math.cos(i * 0.75) * 5;

/** Around the shaft: a plain ring where it turns evenly, a wave where its vibration has grown. */
const FAULT = { from: 18, to: 86 };
function around(from: number, to: number, height: number): string {
  const points: [number, number][] = [];
  for (let a = from; a <= to; a += 0.5) {
    const turn = (a * Math.PI) / 180;
    const swell = Math.sin(((a - from) / (to - from)) * Math.PI) ** 2;
    const r = MACHINE.ring + Math.sin(turn * 60) * swell * height;
    points.push([MACHINE.x + r * Math.sin(turn), MACHINE.y - r * Math.cos(turn)]);
  }
  return path(points);
}
const EVEN = around(FAULT.to, 360 + FAULT.from, 0);
const GROWN = around(FAULT.from, FAULT.to, 12);

/** Where the line from a card, `dx` from the centre, meets the ring. */
const LEAD = 150;
const LEAD_END = MACHINE.y - Math.sqrt(MACHINE.ring ** 2 - LEAD ** 2);

function Card({ x, title, children }: { x: number; title: string; children: ReactNode }) {
  return (
    <g transform={`translate(${x} ${CARD.y})`}>
      <rect className="cv-card" width={CARD.width} height={CARD.height} rx="10" />
      <text className="cv-title" x={PLOT.left} y="27">
        {title}
      </text>
      <path
        className="cv-grid"
        d={[PLOT.top, 79, PLOT.bottom].map((y) => `M${PLOT.left} ${y}H${PLOT.right}`).join("")}
      />
      {children}
    </g>
  );
}

export function SignInCover() {
  const foot = CARD.y + CARD.height;
  return (
    <div className="cover" aria-hidden="true">
      <div className="stage">
        <svg viewBox="0 0 1000 1000">
          <path className="cv-ring" d={EVEN} />
          <path className="cv-ring alert" d={GROWN} />
          <path className="cv-lead" d={`M${MACHINE.x - LEAD} ${foot}V${LEAD_END}`} />
          <path className="cv-lead alert" d={`M${MACHINE.x + LEAD} ${foot}V${LEAD_END}`} />
          <circle className="cv-now" cx={MACHINE.x - LEAD} cy={LEAD_END} r="5" />
          <circle className="cv-now alert" cx={MACHINE.x + LEAD} cy={LEAD_END} r="5" />
          <Card x={CARD.x} title="Measured and expected">
            <path className="cv-expected" d={across(usual)} />
            <path className="cv-measured" d={across(measured)} />
            <circle className="cv-now" cx={PLOT.right} cy={measured(48)} r="4.5" />
          </Card>
          <Card x={1000 - CARD.x - CARD.width} title="Time to limit">
            <path className="cv-band" d="M122 92C160 84 204 60 246 42V80C204 86 160 91 122 92Z" />
            <path className="cv-limit" d={`M${PLOT.left} ${LIMIT}H${PLOT.right}`} />
            <path
              className="cv-measured"
              d="M16 106L26 104L36 107L46 103L56 105L66 101L76 103L86 99L96 100L106 95L114 96L122 92"
            />
            <path className="cv-forecast" d="M122 92C160 86 194 72 219 58L246 45" />
            <circle className="cv-now" cx="122" cy="92" r="4.5" />
            <circle className="cv-alert" cx="219" cy={LIMIT} r="6" />
          </Card>
        </svg>
      </div>
    </div>
  );
}
