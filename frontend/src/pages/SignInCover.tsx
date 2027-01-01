import type { ReactNode } from "react";

/**
 * The picture on the left of the sign-in page: a plant that mirrors about its centre line, the
 * points the platform watches on it, and what it makes of them. Decoration only, so it is hidden
 * from screen readers. The plant is drawn by art/plant.py; the stylesheet picks day or night.
 */

/** Sensor marks for the right half, in the picture's 1000 by 1000 (printed by art/plant.py). */
const MARKS = [
  [631.2, 685], // motor
  [823.9, 538.2], // storage tank
  [698.4, 434.2], // sphere
  [579.8, 369.6], // column
  [600.4, 276.1], // fired heater
] as const;
const COMPRESSOR = { x: 728.6, y: 630.1 };

const CARD = { x: 32, y: 110, width: 310, height: 184 };
const PLOT = { left: 18, right: 292, top: 50, bottom: 164 };
const LIMIT = 74;

/** A healthy machine: the measured value keeps to the expected one. */
function history(): { measured: string; expected: string; end: number } {
  const steps = 54;
  let end = 0;
  const line = (value: (i: number) => number) =>
    Array.from({ length: steps + 1 }, (_, i) => {
      end = value(i);
      const x = PLOT.left + (i / steps) * (PLOT.right - PLOT.left);
      return `${i ? "L" : "M"}${x.toFixed(1)} ${end.toFixed(1)}`;
    }).join("");
  const usual = (i: number) => 107 + Math.sin(i * 0.28) * 20;
  const expected = line(usual);
  const measured = line((i) => usual(i) + Math.sin(i * 2.3) * 4 + Math.cos(i * 0.75) * 7);
  return { measured, expected, end };
}
const HISTORY = history();

function Card({ x, title, children }: { x: number; title: string; children: ReactNode }) {
  return (
    <g transform={`translate(${x} ${CARD.y})`}>
      <rect className="cv-card" width={CARD.width} height={CARD.height} rx="10" />
      <text className="cv-title" x={PLOT.left} y="30">
        {title}
      </text>
      <path
        className="cv-grid"
        d={[PLOT.top, 88, 126, PLOT.bottom].map((y) => `M${PLOT.left} ${y}H${PLOT.right}`).join("")}
      />
      {children}
    </g>
  );
}

export function SignInCover() {
  const right = 1000 - CARD.x - CARD.width;
  const foot = CARD.y + CARD.height;
  return (
    <div className="cover" aria-hidden="true">
      <div className="stage">
        <svg viewBox="0 0 1000 1000">
          <Card x={CARD.x} title="Measured and expected">
            <path className="cv-expected" d={HISTORY.expected} />
            <path className="cv-measured" d={HISTORY.measured} />
            <circle className="cv-now" cx={PLOT.right} cy={HISTORY.end} r="5" />
          </Card>
          <Card x={right} title="Time to limit">
            <path
              className="cv-band"
              d="M146 124C190 112 240 78 292 50V106C240 114 190 122 146 124Z"
            />
            <path className="cv-limit" d={`M${PLOT.left} ${LIMIT}H${PLOT.right}`} />
            <path
              className="cv-measured"
              d="M18 145L28 142L38 146L48 143L58 145L68 141L78 144L88 139L98 141L108 135L118 136L128 129L137 129L146 124"
            />
            <path className="cv-forecast" d="M146 124C190 116 230 94 262 74L292 56" />
            <circle className="cv-now" cx="146" cy="124" r="5" />
            <circle className="cv-alert" cx="262" cy={LIMIT} r="7" />
          </Card>
          <path className="cv-lead" d={`M${1000 - COMPRESSOR.x} ${foot}V${COMPRESSOR.y - 11}`} />
          <path className="cv-lead alert" d={`M${COMPRESSOR.x} ${foot}V${COMPRESSOR.y - 11}`} />
          {MARKS.flatMap(([x, y]) => [x, 1000 - x].map((at) => <Mark key={at} x={at} y={y} />))}
          <Mark x={1000 - COMPRESSOR.x} y={COMPRESSOR.y} />
          <Mark x={COMPRESSOR.x} y={COMPRESSOR.y} alert />
        </svg>
      </div>
    </div>
  );
}

function Mark({ x, y, alert = false }: { x: number; y: number; alert?: boolean }) {
  return (
    <g className={alert ? "cv-mark alert" : "cv-mark"}>
      <circle className="halo" cx={x} cy={y} r={alert ? 20 : 13} />
      <circle className="dot" cx={x} cy={y} r={alert ? 8 : 5.5} />
    </g>
  );
}
