import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";

import { errorMessages } from "../../api/client";
import {
  type Group,
  type Grouping,
  fetchBreakdown,
  fetchRepeatedFindings,
} from "../../api/reports";
import { formatDate } from "../../app/format";
import { Empty, IdChip, Panel, Problems } from "../../components/ui";
import { MonthBars } from "./MonthBars";
import { hours, lastYear, monthText, rate } from "./reportsModel";

const plural = (n: number, one: string) => `${n} ${one}${n === 1 ? "" : "s"}`;

/** Is the programme improving? The last twelve months, whatever the window above. */
export function MonthsPanel({ scope }: { scope: string | null }) {
  const [period] = useState(() => lastYear(new Date()));
  const found = useQuery({
    queryKey: ["reports", "months", scope, period.start],
    queryFn: ({ signal }) => fetchBreakdown("month", scope, period, signal),
  });
  const months = found.data ?? [];
  return (
    <Panel title="Month by month, last 12 months">
      {found.isError ? (
        <Problems messages={errorMessages(found.error)} />
      ) : !found.data ? (
        <p className="sec s13">Loading…</p>
      ) : (
        <div className="three">
          <MonthBars
            title="False alerts"
            unit="per model-week"
            aim={{ value: months[0]?.indicators.false_target ?? 1, label: "Aim: at most 1" }}
            points={months.map(({ key, indicators: i }) => ({
              month: key,
              value: i.false_per_model_week,
              detail:
                i.false_per_model_week === null
                  ? "Nothing scored"
                  : `${rate(i.false_per_model_week)}, from ${plural(i.false_alerts, "false alert")}`,
            }))}
          />
          <MonthBars
            title="Early-warning lead time"
            unit="median, days"
            points={months.map(({ key, indicators: i }) => ({
              month: key,
              value: i.median_lead_h === null ? null : i.median_lead_h / 24,
              detail:
                i.median_lead_h === null
                  ? "No finding with a time"
                  : `${hours(i.median_lead_h)}, over ${plural(i.lead_cases, "finding")}`,
            }))}
          />
          <MonthBars
            title="True findings"
            unit="cases closed"
            whole
            points={months.map(({ key, indicators: i }) => ({
              month: key,
              value: i.true_findings,
              detail: `${plural(i.true_findings, "finding")}, ${i.avoided} before a failure`,
            }))}
          />
        </div>
      )}
    </Panel>
  );
}

const GROUPINGS: { value: Grouping; label: string }[] = [
  { value: "unit", label: "By unit" },
  { value: "type", label: "By equipment type" },
  { value: "month", label: "By month" },
];

/** Where does it work, and where not? */
export function BreakdownPanel({ scope, days }: { scope: string | null; days: number }) {
  const [by, setBy] = useState<Grouping>("unit");
  const found = useQuery({
    queryKey: ["reports", "breakdown", by, scope, days],
    queryFn: ({ signal }) => fetchBreakdown(by, scope, days, signal),
  });
  return (
    <Panel
      title={`Where it works, last ${days} days`}
      actions={
        <select
          className="sl"
          style={{ width: 200 }}
          aria-label="Break down"
          value={by}
          onChange={(e) => setBy(e.target.value as Grouping)}
        >
          {GROUPINGS.map((g) => (
            <option key={g.value} value={g.value}>
              {g.label}
            </option>
          ))}
        </select>
      }
    >
      {found.isError ? (
        <Problems messages={errorMessages(found.error)} />
      ) : !found.data ? (
        <p className="sec s13">Loading…</p>
      ) : found.data.length === 0 ? (
        <Empty>Nothing was scored, alerted or closed in this window.</Empty>
      ) : (
        <div className="tw">
          <table className="tb">
            <caption className="sr">
              Indicators {by === "type" ? "by equipment type" : `by ${by}`}
            </caption>
            <thead>
              <tr>
                <th>{by === "month" ? "Month" : by === "unit" ? "Unit" : "Equipment type"}</th>
                <th className="r">False alerts per model-week</th>
                <th className="r">Alerts</th>
                <th className="r">True findings</th>
                <th className="r">Avoided events</th>
                <th className="r">Lead time</th>
                <th className="r">Case cycle time</th>
              </tr>
            </thead>
            <tbody>
              {found.data.map((g) => (
                <Row key={g.key} group={g} by={by} />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}

function Row({ group: { key, label, indicators: i }, by }: { group: Group; by: Grouping }) {
  return (
    <tr>
      <th scope="row">{by === "month" ? monthText(key) : label}</th>
      <td className="num r">
        {rate(i.false_per_model_week)}
        {i.false_per_model_week !== null && i.false_per_model_week > i.false_target && (
          <span className="meta"> above aim</span>
        )}
      </td>
      <td className="num r">{i.alerts}</td>
      <td className="num r">{i.true_findings}</td>
      <td className="num r">{i.avoided}</td>
      <td className="num r">{hours(i.median_lead_h)}</td>
      <td className="num r">{hours(i.median_cycle_h)}</td>
    </tr>
  );
}

/** What keeps coming back? Candidates for a root cause analysis. */
export function RepeatsPanel({ scope, days }: { scope: string | null; days: number }) {
  const found = useQuery({
    queryKey: ["reports", "repeats", scope, days],
    queryFn: ({ signal }) => fetchRepeatedFindings(scope, days, signal),
  });
  return (
    <Panel title={`Repeated findings, last ${days} days`}>
      <p className="sec s13">
        The same failure mode confirmed more than once on one equipment. The repair may not have
        removed the cause: consider a root cause analysis.
      </p>
      {found.isError ? (
        <Problems messages={errorMessages(found.error)} />
      ) : !found.data ? (
        <p className="sec s13">Loading…</p>
      ) : found.data.length === 0 ? (
        <Empty>No failure mode came back in this window.</Empty>
      ) : (
        <div className="tw">
          <table className="tb">
            <caption className="sr">Repeated findings</caption>
            <thead>
              <tr>
                <th>Equipment</th>
                <th>Failure mode</th>
                <th className="r">Times confirmed</th>
                <th className="r">Ended in failure</th>
                <th>First and last closed</th>
                <th>Cases</th>
              </tr>
            </thead>
            <tbody>
              {found.data.map((r) => (
                <tr key={`${r.asset_id}-${r.mode_id}`}>
                  <td>
                    <IdChip to={`/assets/${r.asset_id}`}>{r.asset_code}</IdChip>{" "}
                    <span className="meta">{r.asset_name}</span>
                  </td>
                  <td className="wn">{r.mode}</td>
                  <td className="num r">{r.count}</td>
                  <td className="num r">{r.failures}</td>
                  <td>
                    {formatDate(new Date(r.first_closed))} to {formatDate(new Date(r.last_closed))}
                  </td>
                  <td className="wn">
                    {r.case_ids.map((id, i) => (
                      <span key={id}>
                        {i > 0 && ", "}
                        <Link to={`/cases/${id}`}>C-{String(id).padStart(4, "0")}</Link>
                      </span>
                    ))}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}
