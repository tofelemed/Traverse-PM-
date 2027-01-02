import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import type { FalseAlerts, RuleFalseAlerts, SuggestedLimits } from "../../api/models";
import type { AlertRulesIn } from "../../api/types";
import { fakeApi } from "../../test/fakeApi";
import { FalseAlertPanel } from "./FalseAlerts";
import { newDraft, withRules } from "./builderModel";

const RULES: AlertRulesIn = {
  di: { warning: 8.9, alert: 14 },
  sensors: [
    { tag: "K101.PI1031.PV", warning: 3, alert: 5 },
    { tag: "K101.TI1002.PV", warning: 3, alert: 5 },
  ],
};

function rule(
  tag: string | null,
  warning: number,
  alerts: number,
  perWeek: number,
): RuleFalseAlerts {
  return {
    kind: tag ? "sensor" : "di",
    tag_id: tag ? tag.length : null,
    source_name: tag,
    warning,
    alerts,
    per_week: perWeek,
  };
}

function estimate(rules: RuleFalseAlerts[]): FalseAlerts {
  const perWeek = rules.reduce((a, r) => a + r.per_week, 0);
  return {
    per_week: perWeek,
    allowed_per_week: 1,
    accepted: perWeek <= 1,
    holdout_days: 29.8,
    uncertain: false,
    per_rule: true,
    rules,
  };
}

const BEFORE = estimate([
  rule(null, 8.9, 7, 1.64),
  rule("K101.PI1031.PV", 3, 35, 8.21),
  rule("K101.TI1002.PV", 3, 0, 0),
]);
const SUGGESTED: SuggestedLimits = {
  rules: {
    di: { warning: 8.9, alert: 14 },
    sensors: [
      { tag: "K101.PI1031.PV", warning: 6.24, alert: 10.4 },
      { tag: "K101.TI1002.PV", warning: 3, alert: 5 },
    ],
  },
  before: BEFORE,
  after: estimate([
    rule(null, 8.9, 3, 0.7),
    rule("K101.PI1031.PV", 6.24, 1, 0.23),
    rule("K101.TI1002.PV", 3, 0, 0),
  ]),
  met: true,
};

function open(rules = RULES) {
  const applied: AlertRulesIn[] = [];
  const { calls } = fakeApi({
    "POST /versions/42/false-alerts": () => ({ status: 200, body: BEFORE }),
    "POST /versions/42/suggested-limits": () => ({ status: 200, body: SUGGESTED }),
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <FalseAlertPanel versionId={42} rules={rules} onApply={(r) => applied.push(r)} />
    </QueryClientProvider>,
  );
  return { calls, applied, user: userEvent.setup() };
}

describe("false alerts on the hold-out", () => {
  it("counts the rules as set, the noisy ones listed", async () => {
    const { calls } = open();
    expect(await screen.findByText(/Over the limit of 1 a week/)).toBeInTheDocument();
    expect(screen.getByText("9.85 a week")).toBeInTheDocument();
    const rows = screen.getAllByRole("row").map((r) => r.textContent);
    expect(rows).toEqual([
      "RuleWarningA week",
      "K101.PI1031.PV|z| 38.21",
      "Deviation Index8.9 %1.64",
    ]);
    expect(calls.find((c) => c.method === "POST")!.body).toEqual(RULES);
  });

  it("does not ask the server while a limit is empty", async () => {
    const { calls } = open({ ...RULES, di: { ...RULES.di, warning: NaN } });
    expect(await screen.findByText("Counted once every limit is given.")).toBeVisible();
    expect(calls).toEqual([]);
  });

  it("suggests raising only the noisy rule, and applies it when asked", async () => {
    const { applied, user } = open();
    await user.click(await screen.findByRole("button", { name: "Suggest limits" }));
    expect(
      await screen.findByText(/Suggested: 0.93 false alerts a week instead of 9.85/),
    ).toBeVisible();
    expect(screen.getByText("|z| 3 to |z| 6.24")).toBeInTheDocument();
    expect(screen.getByText(/the 2 other rules keep their limits/)).toBeInTheDocument();
    expect(
      screen.getByText(/K101.PI1031.PV needs \|z\| 6.24: above the alert level 5/),
    ).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Apply suggested limits" }));
    expect(applied).toEqual([SUGGESTED.rules]);
  });

  it("puts suggested limits into the draft, leaving persistence and rule choice alone", () => {
    const draft = {
      ...newDraft(),
      di: { warning: 8.9, alert: 14, n: 3, m: 5 },
      sensorRules: [
        { tag: "K101.PI1031.PV", warning: 3, alert: 5 },
        { tag: "K101.TI1002.PV", warning: 3, alert: 5 },
      ],
    };
    const next = withRules(draft, SUGGESTED.rules);
    expect(next.di).toEqual({ warning: 8.9, alert: 14, n: 3, m: 5 });
    expect(next.sensorRules).toEqual([
      { tag: "K101.PI1031.PV", warning: 6.24, alert: 10.4 },
      { tag: "K101.TI1002.PV", warning: 3, alert: 5 },
    ]);
  });
});
