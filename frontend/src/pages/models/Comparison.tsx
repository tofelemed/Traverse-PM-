import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import {
  type AlgorithmComparison,
  type ComparedAlgorithm,
  fetchComparisons,
} from "../../api/models";
import { formatDate, formatDateTime } from "../../app/format";
import { Empty, Panel, Pill } from "../../components/ui";
import { Skeleton } from "../fleet/FleetPage";
import { algorithmName } from "./algorithmName";

/** "6.3 days", "14 h" or "Missed". */
function warningTime(hours: number | null): string {
  if (hours === null) return "Missed";
  return hours >= 48 ? `${(hours / 24).toFixed(1)} days` : `${Math.round(hours)} h`;
}

/**
 * What each algorithm would have found on the same models, data and fault history
 * (`pmp compare`), for the choice of a model's algorithm.
 */
export function ComparisonPanel({ modelId, algorithm }: { modelId: number; algorithm: string }) {
  const [chosen, setChosen] = useState<number | null>(null);
  const { data, isPending, isError, error } = useQuery({
    queryKey: ["models", "comparisons", modelId],
    queryFn: ({ signal }) => fetchComparisons(modelId, signal),
  });
  if (isPending) return <Skeleton rows={5} />;
  if (isError) {
    return (
      <Panel title="Algorithm comparison">
        <p role="alert">{error.message}</p>
      </Panel>
    );
  }
  const c = data.find((x) => x.id === chosen) ?? data[0];
  if (!c) {
    return (
      <Panel title="Algorithm comparison">
        <Empty>
          No comparison covers this model yet. An administrator runs one on the server with the
          command “pmp compare” and a list of past faults.
        </Empty>
      </Panel>
    );
  }
  return (
    <>
      <Panel
        title="Algorithm comparison"
        id="comparison-title"
        actions={
          data.length > 1 && (
            <label className="fld fld-inline">
              Run of
              <select
                className="in"
                value={c.id}
                onChange={(e) => setChosen(Number(e.target.value))}
              >
                {data.map((x) => (
                  <option key={x.id} value={x.id}>
                    {formatDateTime(new Date(x.created_at))}
                  </option>
                ))}
              </select>
            </label>
          )
        }
      >
        <p className="sec">
          {c.models === 1 ? "This model" : `${c.models} models, this one included`}, scored from{" "}
          {formatDate(new Date(c.start))} to {formatDate(new Date(c.end))} with {c.fault_count}{" "}
          known {c.fault_count === 1 ? "fault" : "faults"}. Compared on{" "}
          {formatDateTime(new Date(c.created_at))}.
        </p>
        <Totals comparison={c} algorithm={algorithm} />
        <p className="sec" style={{ marginTop: 12 }}>
          As deployed: at the limits training and Suggest limits propose, with the alert rule on
          every sensor. At equal false alerts: with every algorithm’s limits scaled to at most{" "}
          {c.target_false_per_model_week} false alerts per model a week. That scale is chosen on the
          same period, so it ranks the algorithms and does not predict their performance.
        </p>
      </Panel>
      <Panel
        title="Warning before the faults on this equipment, as deployed"
        id="comparison-faults"
      >
        {c.faults.length === 0 ? (
          <p className="sec">The period holds no known fault on this equipment.</p>
        ) : (
          <div style={{ overflowX: "auto" }}>
            <table className="tb">
              <caption className="sr">Warning before each fault, as deployed</caption>
              <thead>
                <tr>
                  <th scope="col">Fault</th>
                  {c.candidates.map((x) => (
                    <th key={x.label} scope="col">
                      {name(x)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {c.faults.map((fault, i) => (
                  <tr key={i}>
                    <th scope="row">{fault}</th>
                    {c.candidates.map((x) => (
                      <td key={x.label}>{warningTime(x.with_sensor_rules.lead_h[i] ?? null)}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>
    </>
  );
}

function name(x: ComparedAlgorithm): string {
  return algorithmName(x.algorithm) + x.label.slice(x.algorithm.length);
}

function median(hours: number | null): string {
  return hours === null ? "—" : warningTime(hours);
}

function Totals({
  comparison: c,
  algorithm,
}: {
  comparison: AlgorithmComparison;
  algorithm: string;
}) {
  return (
    <div style={{ overflowX: "auto" }}>
      <table className="tb" aria-labelledby="comparison-title">
        <thead>
          <tr>
            <th scope="col" rowSpan={2}>
              Algorithm
            </th>
            <th scope="colgroup" colSpan={3}>
              As deployed
            </th>
            <th scope="colgroup" colSpan={2}>
              At equal false alerts
            </th>
          </tr>
          <tr>
            <th scope="col">Faults found</th>
            <th scope="col">Median warning</th>
            <th scope="col">False alerts per model a week</th>
            <th scope="col">Faults found</th>
            <th scope="col">Median warning</th>
          </tr>
        </thead>
        <tbody>
          {c.candidates.map((x) => (
            <tr key={x.label}>
              <th scope="row">
                {name(x)} {x.algorithm === algorithm && <Pill tone="info">This version</Pill>}
              </th>
              <td>
                {x.with_sensor_rules.found} of {c.fault_count}
              </td>
              <td>{median(x.with_sensor_rules.median_lead_h)}</td>
              <td>{x.with_sensor_rules.false_per_model_week.toFixed(1)}</td>
              {x.equal_false ? (
                <>
                  <td>
                    {x.equal_false.found} of {c.fault_count}
                  </td>
                  <td>{median(x.equal_false.median_lead_h)}</td>
                </>
              ) : (
                <td colSpan={2}>Target not met at any limit</td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
