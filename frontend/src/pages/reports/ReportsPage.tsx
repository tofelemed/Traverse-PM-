import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { errorMessages } from "../../api/client";
import { type Indicators, fetchIndicators } from "../../api/reports";
import { useScope } from "../../app/scope";
import { downloadCsv } from "../../app/csv";
import { HowTo, Loading, PageHeader, Panel, Problems } from "../../components/ui";
import { BreakdownPanel, MonthsPanel, RepeatsPanel } from "./Trends";
import { hours, percent } from "./reportsModel";

const WINDOWS = [30, 90, 180, 365] as const;

/** One indicator: its figure, what it counts, and the direction it should move. */
function rows(i: Indicators): { name: string; value: string; detail: string; aim: string }[] {
  const perWeek = i.false_per_model_week;
  return [
    {
      name: "False-alert rate",
      value:
        perWeek === null
          ? "n/a"
          : `${perWeek.toLocaleString("en-GB", { maximumFractionDigits: 2 })} per model-week`,
      detail: `${i.false_alerts} of ${i.alerts} alerts (${percent(i.false_share)}) were in cases closed as false alerts, over ${i.model_weeks.toLocaleString("en-GB", { maximumFractionDigits: 1 })} model-weeks scored`,
      aim: `At most ${i.false_target} per model-week`,
    },
    {
      name: "Early-warning lead time",
      value: hours(i.median_lead_h),
      detail: `Median from the first PMP alert to the DCS alarm or the failure, over ${i.lead_cases} true finding${i.lead_cases === 1 ? "" : "s"} with those times`,
      aim: "Longer",
    },
    {
      name: "Diagnostic accuracy",
      value: percent(i.accuracy),
      detail: `True findings whose confirmed failure mode was ranked first, of ${i.ranked} with a ranking`,
      aim: "Higher",
    },
    {
      name: "Case cycle time",
      value: hours(i.median_cycle_h),
      detail: `Median from creation to closure, over ${i.cases_closed} closed case${i.cases_closed === 1 ? "" : "s"}`,
      aim: "Shorter",
    },
    {
      name: "Avoided events",
      value: String(i.avoided),
      detail: `True findings acted on before a functional failure, of ${i.true_findings}`,
      aim: "Higher",
    },
  ];
}

/** PHI-001 §13.2: what the case history says about how well monitoring works. */
export function ReportsPage() {
  const scope = useScope();
  const [days, setDays] = useState<number>(90);
  const code = scope.node?.code ?? null;
  const found = useQuery({
    queryKey: ["reports", "indicators", code, days],
    queryFn: ({ signal }) => fetchIndicators(code, days, signal),
  });
  return (
    <>
      <PageHeader
        title="Performance"
        sub={`Performance indicators from the case history, ${scope.label}`}
        actions={
          <>
            <HowTo title="How to read this view">
              The figures count cases closed and alerts raised in the window, in the plant scope you
              chose. A false alert is an alert in a case closed as a false alert. Model-weeks are
              the time each model was scored normally. Lead time and avoided events come from the
              DCS alarm and failure times recorded when a case closes as a true finding. The months
              always cover the last twelve, the current one so far.
            </HowTo>
            <select
              className="sl"
              aria-label="Window"
              style={{ width: 160 }}
              value={days}
              onChange={(e) => setDays(Number(e.target.value))}
            >
              {WINDOWS.map((d) => (
                <option key={d} value={d}>
                  Last {d} days
                </option>
              ))}
            </select>
            <button
              className="btn btn-s"
              type="button"
              disabled={!found.data}
              onClick={() =>
                found.data &&
                downloadCsv(`pmp-indicators-${code ?? "plant"}-${days}d.csv`, [
                  ["Indicator", "Value", "What it counts", "Aim", "Scope", "Window (days)"],
                  ...rows(found.data).map((r) => [
                    r.name,
                    r.value,
                    r.detail,
                    r.aim,
                    scope.label,
                    days,
                  ]),
                ])
              }
            >
              Export CSV
            </button>
          </>
        }
      />
      {found.isPending ? (
        <Loading what="indicators" />
      ) : found.isError ? (
        <Problems messages={errorMessages(found.error)} />
      ) : (
        <>
          <Panel title="Case-history indicators">
            <div className="tw">
              <table className="tb">
                <caption className="sr">Case-history indicators</caption>
                <thead>
                  <tr>
                    <th scope="col">Indicator</th>
                    <th scope="col" className="r">
                      Value
                    </th>
                    <th scope="col">What it counts</th>
                    <th scope="col">Aim</th>
                  </tr>
                </thead>
                <tbody>
                  {rows(found.data).map((r) => (
                    <tr key={r.name}>
                      <th scope="row">{r.name}</th>
                      <td className="num r">{r.value}</td>
                      <td style={{ whiteSpace: "normal" }}>{r.detail}</td>
                      <td>{r.aim}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Panel>
          <MonthsPanel scope={code} />
          <BreakdownPanel scope={code} days={days} />
          <RepeatsPanel scope={code} days={days} />
        </>
      )}
    </>
  );
}
