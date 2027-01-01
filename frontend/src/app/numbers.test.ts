import { describe, expect, it } from "vitest";

import { numberField, readNumber } from "./numbers";

describe("numbers as people type them", () => {
  it.each([
    ["42000", 42000],
    [" 42000.5 ", 42000.5],
    ["42000,5", 42000.5],
    ["0,125", 0.125],
    ["1.250", 1.25],
    ["-500", -500],
    ["−3,2", -3.2], // a typographic minus sign, as pasted from a document
    ["42 000", 42000],
    ["42\u00a0000,50", 42000.5],
    ["1,250,000", 1250000],
    ["1.250.000", 1250000],
    ["1,250.75", 1250.75],
    ["1.250,75", 1250.75],
  ])("reads %j as %d", (text, value) => expect(readNumber(text)).toBe(value));

  it.each(["42,000", "about 500", "12.5.3", "1,25,000", "42k", "$500", "", "-", "1e5"])(
    "refuses %j instead of guessing",
    (text) => expect(readNumber(text)).toBeNull(),
  );

  it("says what is wrong with a field", () => {
    const problems: string[] = [];
    expect(numberField("", "alarm low", problems, true)).toBeNull();
    expect(problems).toEqual([]);
    numberField("", "range low", problems);
    numberField("42,000", "range high", problems);
    expect(problems).toEqual([
      "Give the range low.",
      "The range high is not clear as a number. Write it as 42000 or 42000.5.",
    ]);
  });
});
