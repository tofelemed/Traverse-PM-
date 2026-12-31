import type { AssetLoops, InstrumentCondition, LoopChoices, LoopResult } from "../src/api/loops";

const HOUR = 3_600_000;
const iso = (t: number) => new Date(t).toISOString();

/** A valve that sticks since half a day, after a while in manual; its transmitter failed once. */
export function loopsOf(now: number): AssetLoops {
  const last = Math.floor(now / HOUR) * HOUR;
  const result = (hoursAgo: number): LoopResult => {
    const manual = hoursAgo >= 14 && hoursAgo < 18;
    const sticks = hoursAgo < 12;
    const score = sticks ? 0.78 : 0;
    return {
      window_start: iso(last - (hoursAgo + 12) * HOUR),
      window_end: iso(last - hoursAgo * HOUR),
      recalculated: false,
      diagnosis: manual
        ? "EXCLUDED_MODE"
        : sticks
          ? "SUSPECTED_FINAL_ELEMENT_NONLINEARITY"
          : "NO_CALL",
      severity: sticks ? "HIGH" : "LOW",
      confidence: score,
      grade: manual ? "NOT_ASSESSABLE" : sticks ? "FINDING" : "ACCEPTABLE",
      control_mode: manual ? "MANUAL" : "AUTO",
      stiction_state: manual ? null : sticks ? "QUALIFIED" : "NO_EVIDENCE",
      stiction_score: manual ? null : score,
      recommendation: sticks ? "Test the valve for sticking" : "",
      figures: { rmse: 0.62, reversals_per_hour: 74, op_travel: null },
      limits: ["NO_VP"],
    };
  };
  const condition = (
    hoursAgo: number,
    more: Partial<InstrumentCondition> & Pick<InstrumentCondition, "status">,
  ): InstrumentCondition => ({
    source: "Diagnostics",
    code: "40",
    message: "",
    cause: "",
    remedy: "",
    measurement_impact: "UNKNOWN",
    severity: 4,
    confidence_pct: null,
    started_at: iso(last - hoursAgo * HOUR),
    ended_at: null,
    ...more,
  });
  const instrument = { site: "SITE-A", why_unknown: null, changes_only: true, loops: [] };
  return {
    loops: [
      {
        site: "SITE-A",
        loop_id: "FIC1001",
        valve_id: null,
        stale: false,
        results: Array.from({ length: 24 }, (_, i) => result(23 - i)),
      },
    ],
    instruments: [
      {
        ...instrument,
        device_id: "d-1",
        tag_name: "FT1001",
        status: "Good",
        last_known: "Good",
        verified_at: iso(last - 5 * HOUR),
        conditions: [
          condition(8, {
            status: "Failure",
            code: "50",
            message: "Signal out of range",
            cause: "Broken signal wire",
            remedy: "Check the wiring",
            ended_at: iso(last - 5 * HOUR),
          }),
        ],
      },
      {
        ...instrument,
        device_id: "d-2",
        tag_name: "FV1001",
        status: "Maintenance required",
        last_known: "Maintenance required",
        verified_at: iso(last - 3 * HOUR),
        conditions: [condition(3, { status: "Maintenance required" })],
      },
    ],
  };
}

const SITE = "SITE-A";
export const loopChoices: LoopChoices = {
  loops: [
    { site: SITE, loop_id: "FIC1001", valve_id: null, linked: true, suggested: true },
    { site: SITE, loop_id: "PIC1002", valve_id: null, linked: false, suggested: false },
  ],
  instruments: [
    { site: SITE, device_id: "d-1", tag_name: "FT1001", linked: true, suggested: true },
    { site: SITE, device_id: "d-2", tag_name: "FV1001", linked: true, suggested: true },
    { site: SITE, device_id: "d-3", tag_name: "PT1002", linked: false, suggested: false },
  ],
};
