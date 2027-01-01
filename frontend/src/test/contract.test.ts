import { describe, expect, it } from "vitest";

import { type Exchange, offContract } from "./contract";

const TOTALS = { total: 9, open: 3, action_required: 1, overdue: 0, closed_30d: 2 };
const ask = (given: Partial<Exchange>): string[] =>
  offContract({
    method: "GET",
    path: "/cases/totals",
    query: new URLSearchParams(),
    status: 200,
    answer: TOTALS,
    ...given,
  });

describe("the stand-in servers against the API's description", () => {
  it("lets through what the server would say", () => {
    expect(ask({})).toEqual([]);
    const refusal = { type: "about:blank", title: "Not found", status: 404, code: "not_found" };
    expect(ask({ status: 404, answer: refusal })).toEqual([]);
  });

  it("finds a field that is missing, one the server does not send, and a wrong type", () => {
    const { overdue, ...rest } = TOTALS;
    expect(ask({ answer: { ...rest, late: overdue, open: "3" } }).join("\n")).toMatch(
      /(?=[^]*late)(?=[^]*'overdue')(?=[^]*\.open should be integer)/,
    );
  });

  it("finds an operation, a status and a parameter the server does not have", () => {
    expect(ask({ path: "/cases/totals/all" })).toHaveLength(1);
    expect(ask({ status: 201 })).toHaveLength(1);
    expect(ask({ query: new URLSearchParams("colour=red") })).toHaveLength(1);
  });

  it("finds a request the server would not take", () => {
    const sent = { ids: [], comment: null };
    const answer: unknown[] = [];
    expect(ask({ method: "POST", path: "/alerts/ack", sent, answer })).toHaveLength(1);
    expect(ask({ method: "POST", path: "/alerts/ack", sent: { ids: [1] }, answer })).toEqual([]);
  });
});
