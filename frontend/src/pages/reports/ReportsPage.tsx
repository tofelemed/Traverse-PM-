import { useQuery } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";

import { type Indicators, fetchIndicators } from "../../api/reports";
import { useScope } from "../../app/scope";
import { downloadCsv } from "../../app/csv";
import { FilterSelect } from "../../components/filters";
import { HowTo, PageHeader, Panel } from "../../components/ui";
import { unread } from "../../components/unread";
import { BreakdownPanel, MonthsPanel, RepeatsPanel } from "./Trends";
import { count, hours, lead, money, percent } from "./reportsModel";

const WINDOWS = [30, 90, 180, 365] as const;

/** One indicator: its figure, what it counts, and the direction it should move. */
function rows(i: Indicators): { name: string; value: string; detail: string; aim: string }[] {
  const perWeek = i.false_per_model_week;
  const failures = i.failures_announced + i.failures_late + i.failures_missed;
  const late = i.detected_late ? `, ${i.detected_late} detected late` : "";
  return [
    {
      name: "False-alert rate",
      value:
        perWeek === null
          ? "n/a"
          : `${perWeek.toLocaleString("en-GB", { maximumFractionDigits: 2 })} per model-week`,
      detail: `${i.false_alerts} false, ${i.judged} of ${count(i.alerts, "alert")} judged, ${i.model_weeks.toLocaleString("en-GB", { maximumFractionDigits: 1 })} model-weeks`,
      aim: `At most ${i.false_target}`,
    },
    {
      name: "Warnings",
      value: String(i.warnings),
      detail: "On the watch list, not judged",
      aim: "—",
    },
    {
      name: "Early-warning lead time",
      value: lead(i.median_lead_h),
      detail:
        `Median of ${count(i.lead_cases, "true finding")}${late}` +
        (i.median_first_lead_h === null
          ? ""
          : `; ${lead(i.median_first_lead_h)} from the first deviation`),
      aim: "Longer",
    },
    {
      name: "Failures announced",
      value: failures ? `${i.failures_announced} of ${failures}` : "No failure",
      detail: failures ? `${i.failures_late} alerted late, ${i.failures_missed} missed` : "—",
      aim: "All",
    },
    {
      name: "Diagnostic accuracy",
      value: percent(i.accuracy),
      detail: count(i.ranked, "ranked finding"),
      aim: "Higher",
    },
    {
      name: "Case cycle time",
      value: hours(i.median_cycle_h),
      detail: `Median of ${count(i.cases_closed, "closed case")}`,
      aim: "Shorter",
    },
    {
      name: "Avoided events",
      value: String(i.avoided),
      detail: `Of ${count(i.true_findings, "true finding")}`,
      aim: "Higher",
    },
    {
      name: "Estimated value",
      value: i.valued ? money(i.value, i.currency) : "n/a",
      detail: `Given for ${i.valued} of ${count(i.true_findings, "true finding")}`,
      aim: "Higher",
    },
  ];
}

/** PHI-001 §13.2: what the case history says about how well monitoring works. */
export function ReportsPage() {
  const scope = useScope();
  const [params, setParams] = useSearchParams();
  const days = WINDOWS.find((d) => String(d) === params.get("window")) ?? 90;
  const code = scope.node?.code ?? null;
  const found = useQuery({
    queryKey: ["reports", "indicators", code, days],
    queryFn: ({ signal }) => fetchIndicators(code, days, signal),
  });
  return (
    <>
      <PageHeader
        title="Performance"
        actions={
          <>
            <HowTo title="How to read this view">
              <strong>Judged:</strong> by the outcome of its case, or in Alerts, To judge.{" "}
              <strong>Model-weeks:</strong> time the models were scored normally.{" "}
              <strong>Lead time:</strong> the alert to the DCS alarm or the failure.{" "}
              <strong>Accuracy:</strong> the confirmed failure mode was ranked first.{" "}
              <strong>Avoided event:</strong> marked as one when the case was closed.
            </HowTo>
            <FilterSelect
              label="Window"
              all={null}
              value={String(days)}
              options={WINDOWS.map((d) => ({ value: String(d), label: `${d} days` }))}
              onChange={(v) => {
                params.set("window", v);
                setParams(params, { replace: true });
              }}
            />
            <button
              className="btn btn-s"
              type="button"
              disabled={!found.data}
              onClick={() =>
                found.data &&
                downloadCsv(`pmp-indicators-${code ?? "plant"}-${days}d.csv`, [
                  ["Indicator", "Value", "Basis", "Aim", "Scope", "Window (days)"],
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
      {!found.data ? (
        unread([found], 3)
      ) : (
        <>
          <Panel title="Indicators">
            <div className="tw">
              <table className="tb">
                <caption className="sr">Case-history indicators</caption>
                <thead>
                  <tr>
                    <th scope="col">Indicator</th>
                    <th scope="col" className="r">
                      Value
                    </th>
                    <th scope="col">Basis</th>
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
