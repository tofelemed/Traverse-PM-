import { useState } from "react";

import type { OpenRisk } from "../../api/reports";
import { formatDay } from "../../app/format";
import { ActBy } from "../../components/ActBy";
import { useFirstRows } from "../../components/useFirstRows";
import { Criticality } from "../../components/Criticality";
import { Empty, HowTo, Panel, Pill, RecordLink } from "../../components/ui";
import { oldForecast } from "../diagnostics/forecastModel";
import { type RiskTime, riskLevels, riskTime, riskTimes } from "./reportsModel";

type Cell = { level: string; time: RiskTime } | null;

/** What may fail next, by what it matters and how soon: a risk matrix over the equipment. */
export function OpenRiskPanel({ risks }: { risks: readonly OpenRisk[] }) {
  const [cell, setCell] = useState<Cell>(null);
  const inCell = (r: OpenRisk, c: Cell) =>
    !c || ((r.criticality ?? "") === c.level && riskTime(r) === c.time);
  const times = riskTimes(risks);
  const listed = risks.filter((r) => inCell(r, cell));
  const { shown, more } = useFirstRows(listed);
  return (
    <Panel
      title="Open risk"
      actions={
        <HowTo title="Open risk">
          Equipment with an active alert now, by criticality and by how soon a limit may be reached.
          Choose a number to list only that equipment.
        </HowTo>
      }
    >
      {risks.length === 0 ? (
        <Empty>No equipment has an active alert.</Empty>
      ) : (
        <>
          <div className="tw">
            <table className="tb">
              <caption className="sr">Equipment at risk by criticality and time to limit</caption>
              <thead>
                <tr>
                  <th scope="col">Criticality</th>
                  {times.map((t) => (
                    <th key={t.key} scope="col" className="num">
                      {t.label}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {riskLevels(risks).map((level) => (
                  <tr key={level}>
                    <th scope="row">{level || "Not set"}</th>
                    {times.map((t) => {
                      const here = { level, time: t.key };
                      const n = risks.filter((r) => inCell(r, here)).length;
                      const on = cell?.level === level && cell.time === t.key;
                      return (
                        <td key={t.key} className="num">
                          {n === 0 ? (
                            <span className="sec">0</span>
                          ) : (
                            <button
                              type="button"
                              className="idc pick"
                              aria-pressed={on}
                              aria-label={`${n} of criticality ${level || "not set"}, ${t.label.toLowerCase()}`}
                              onClick={() => setCell(on ? null : here)}
                            >
                              {n}
                            </button>
                          )}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="tw" style={{ marginTop: 16 }}>
            <table className="tb">
              <caption className="sr">Equipment at risk</caption>
              <thead>
                <tr>
                  <th scope="col">Equipment</th>
                  <th scope="col">Criticality</th>
                  <th scope="col">Alert since</th>
                  <th scope="col">Limit, earliest</th>
                  <th scope="col">Act by</th>
                  <th scope="col">Case</th>
                </tr>
              </thead>
              <tbody>
                {shown.map((r) => (
                  <tr key={r.asset_id}>
                    <td>
                      <RecordLink to={`/assets/${r.asset_id}`}>{r.asset_code}</RecordLink>
                    </td>
                    <td>
                      <Criticality of={r} />
                    </td>
                    <td>{formatDay(new Date(r.raised_at))}</td>
                    <td>
                      {r.held_until
                        ? `Outage until ${formatDay(new Date(r.held_until))}`
                        : r.limit_at
                          ? [formatDay(new Date(r.limit_at)), oldForecast(r.forecast_at)]
                              .filter(Boolean)
                              .join(", ")
                          : r.forecast_at
                            ? "Not within 30 days"
                            : "No forecast"}
                    </td>
                    <td>{r.act_by ? <ActBy of={r} /> : "—"}</td>
                    <td>
                      {r.case_id ? (
                        <RecordLink to={`/cases/${r.case_id}`}>{r.case_number}</RecordLink>
                      ) : r.limit_at ? (
                        <Pill tone="warning">No case</Pill>
                      ) : (
                        "No case"
                      )}
                      {r.other_case_id && (
                        <div className="s13">
                          <RecordLink to={`/cases/${r.other_case_id}`}>
                            {r.other_case_number}
                          </RecordLink>{" "}
                          is for another alert
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {more}
        </>
      )}
    </Panel>
  );
}
