import { describe, expect, it } from "vitest";

import { loopsOf } from "../../../e2e/loopMock";
import {
  conditionText,
  figures,
  findings,
  history,
  notAssessed,
  stictionText,
  verdictText,
} from "./loopModel";

const { loops, instruments } = loopsOf(Date.parse("2026-12-14T10:00:00Z"));
const results = loops[0]!.results;

describe("control loop results in words", () => {
  it.each([
    ["NO_CALL", "No fault found"],
    ["EXCLUDED_MODE", "Not assessed: the loop was not in automatic"],
    ["EXCLUDED_SHUTDOWN", "Not assessed: shutdown"],
    ["SUSPECTED_STICTION", "Suspected: a sticking valve"],
    ["CLASSIFIED_OSCILLATION", "Signs of oscillation"],
    ["CONFIRMED_SOMETHING_NEW", "Confirmed: something new"],
    ["A_NEW_VERDICT", "A new verdict"],
  ])("%s", (diagnosis, words) => {
    expect(verdictText(diagnosis)).toBe(words);
  });

  it("does not call a window that was not judged free of sticking", () => {
    const manual = results.find((r) => r.grade === "NOT_ASSESSABLE")!;
    expect(stictionText(manual)).toBe("Not assessed");
    expect(stictionText(results[0]!)).toBe("No signs of sticking");
    expect(stictionText(results.at(-1)!)).toBe("Signs of sticking, evidence 0.78 of 1");
  });

  it("leaves out figures that were not evaluated, instead of showing 0", () => {
    expect(figures(results.at(-1)!).map(([label]) => label)).toEqual([
      "Control error (RMS)",
      "Reversals per hour",
    ]);
  });

  it("joins the windows in manual into one period", () => {
    const periods = notAssessed(results);
    expect(periods).toHaveLength(1);
    expect((periods[0]!.to - periods[0]!.from) / 3_600_000).toBe(4);
  });
});

describe("instrument conditions", () => {
  it("lists what still holds first", () => {
    expect(history(instruments).map((c) => c.tag)).toEqual(["FV1001", "FT1001"]);
  });

  it("names the source when the report has no text", () => {
    expect(history(instruments).map(conditionText)).toEqual([
      "Reported by Diagnostics",
      "Signal out of range",
    ]);
  });

  it("counts what needs attention, but nothing from an old result", () => {
    expect(findings(loops, instruments)).toBe(2);
    expect(findings([{ ...loops[0]!, stale: true }], instruments)).toBe(1);
  });
});
