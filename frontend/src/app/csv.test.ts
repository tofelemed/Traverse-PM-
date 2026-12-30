import { describe, expect, it } from "vitest";

import { csvText } from "./csv";

describe("CSV export", () => {
  it("quotes every cell and keeps formula-like text as text", () => {
    expect(
      csvText([
        ["a", 'say "hi"', 3],
        ["=SUM(A1)", "-5", -5],
      ]),
    ).toBe('"a","say ""hi""","3"\n"\'=SUM(A1)","\'-5","-5"');
  });
});
