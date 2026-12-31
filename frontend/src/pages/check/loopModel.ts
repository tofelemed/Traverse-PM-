import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import {
  type Instrument,
  type InstrumentCondition,
  type Loop,
  type LoopResult,
  fetchAssetLoops,
} from "../../api/loops";
import { formatDuration } from "../../app/format";
import type { ToneName } from "../../components/ui";

const BAND: Record<string, string> = {
  CONFIRMED: "Confirmed",
  SUSPECTED: "Suspected",
  DETECTED: "Detected",
  CLASSIFIED: "Signs of",
};

const CAUSE: Record<string, string> = {
  FINAL_ELEMENT_NONLINEARITY: "a valve that does not follow its signal",
  STICTION: "a sticking valve",
  OSCILLATION: "oscillation",
  OSCILLATION_TUNING: "oscillation from the controller tuning",
};

/** "Suspected: a sticking valve", from SUSPECTED_STICTION; unknown words stay readable. */
export function verdictText(diagnosis: string): string {
  if (diagnosis === "NO_CALL") return "No fault found";
  if (diagnosis === "INSUFFICIENT_DATA") return "Not assessed: too little data";
  if (diagnosis === "EXCLUDED_MODE") return "Not assessed: the loop was not in automatic";
  const [first = "", ...rest] = diagnosis.split("_");
  const cause = CAUSE[rest.join("_")] ?? rest.join(" ").toLowerCase();
  if (first === "EXCLUDED") return `Not assessed: ${cause}`;
  const band = BAND[first];
  if (band) return first === "CLASSIFIED" ? `${band} ${cause}` : `${band}: ${cause}`;
  const plain = diagnosis.replace(/_/g, " ").toLowerCase();
  return plain.charAt(0).toUpperCase() + plain.slice(1);
}

export const GRADE: Record<LoopResult["grade"], { label: string; tone: ToneName }> = {
  ACCEPTABLE: { label: "Acceptable", tone: "success" },
  NO_FAULT_LIMITED: { label: "No fault found, with limits", tone: "info" },
  SYMPTOM_ONLY: { label: "Symptom", tone: "warning" },
  FINDING: { label: "Finding", tone: "danger" },
  NOT_ASSESSABLE: { label: "Not assessed", tone: "unknown" },
};

export function stictionText(r: LoopResult): string {
  if (r.stiction_state === null) return "Not assessed";
  const score = (r.stiction_score ?? 0).toFixed(2);
  if (r.stiction_state === "QUALIFIED") return `Signs of sticking, evidence ${score} of 1`;
  if (r.stiction_state === "NO_EVIDENCE") return "No signs of sticking";
  return `${r.stiction_state.replace(/_/g, " ").toLowerCase()}, evidence ${score} of 1`;
}

export const MODE: Record<string, string> = {
  AUTO: "Automatic",
  MANUAL: "Manual",
  MIXED: "Partly manual",
};

const FIGURES: [string, string, (v: number) => string][] = [
  ["rmse", "Control error (RMS)", (v) => v.toFixed(2)],
  ["reversals_per_hour", "Reversals per hour", (v) => v.toFixed(0)],
  ["op_travel", "Controller output travel", (v) => `${v.toFixed(0)} %`],
  ["validated_period_s", "Period of oscillation", (v) => formatDuration(v * 1000)],
  ["saturation_pct", "Time at an output limit", (v) => `${(v * 100).toFixed(0)} %`],
];

/** The figures of a window that were evaluated. */
export function figures(r: LoopResult): [string, string][] {
  return FIGURES.flatMap(([key, label, show]) => {
    const v = r.figures[key];
    return v === null || v === undefined ? [] : [[label, show(v)] as [string, string]];
  });
}

/** Consecutive windows that were not assessed, as periods to shade on the chart. */
export function notAssessed(results: LoopResult[]): { from: number; to: number; reason: string }[] {
  const out: { from: number; to: number; reason: string }[] = [];
  let before: LoopResult | null = null;
  for (const r of results) {
    const end = Date.parse(r.window_end);
    if (r.grade === "NOT_ASSESSABLE") {
      const last = out.at(-1);
      if (last && before?.grade === "NOT_ASSESSABLE") last.to = end;
      else out.push({ from: end - 3_600_000, to: end, reason: verdictText(r.diagnosis) });
    }
    before = r;
  }
  return out;
}

export type HistoryItem = InstrumentCondition & { tag: string };

export function tagOf(i: Instrument): string {
  return i.tag_name ?? i.device_id;
}

/** The conditions of all instruments: those that still hold first, then the newest. */
export function history(instruments: Instrument[]): HistoryItem[] {
  return instruments
    .flatMap((i) => i.conditions.map((c) => ({ ...c, tag: tagOf(i) })))
    .sort((a, b) =>
      (a.ended_at === null) !== (b.ended_at === null)
        ? a.ended_at === null
          ? -1
          : 1
        : b.started_at.localeCompare(a.started_at),
    );
}

export function conditionText(c: InstrumentCondition): string {
  return c.message || `Reported by ${c.source || "the diagnostic system"}`;
}

/** What needs attention, for the label of the tab. */
export function findings(loops: Loop[], instruments: Instrument[]): number {
  const bad = loops.filter((l) => {
    const grade = l.results.at(-1)?.grade;
    return !l.stale && (grade === "FINDING" || grade === "SYMPTOM_ONLY");
  }).length;
  return bad + instruments.filter((i) => i.status !== "Good" && i.status !== "Unknown").length;
}

const DAY = 86_400_000;

/** How many days back the results are needed to fill the page's window. */
function useDays(from: number): number {
  const [now] = useState(() => Date.now());
  return Math.min(90, Math.max(1, Math.ceil((now - from) / DAY)));
}

export function useAssetLoops(assetId: number, from: number) {
  const days = useDays(from);
  return useQuery({
    queryKey: ["assets", assetId, "loops", days],
    queryFn: ({ signal }) => fetchAssetLoops(assetId, days, signal),
  });
}
