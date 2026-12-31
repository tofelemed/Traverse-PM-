import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { fetchPriorityMatrix, savePriority } from "../../api/alerts";
import { errorMessages } from "../../api/client";
import type { PriorityCell } from "../../api/types";
import { HowTo, Loading, PageHeader, Panel, Problems } from "../../components/ui";

const CRITICALITY = [
  { value: "A", label: "A, critical" },
  { value: "B", label: "B, important" },
  { value: "C", label: "C, other" },
];
const SEVERITY = [
  { value: "Alert", label: "Alert" },
  { value: "Warning", label: "Warning" },
];
const key = (criticality: string, severity: string) => `${criticality}:${severity}`;

/** Which priority an alert gets from the equipment's criticality and its severity (ISA-18.2). */
export function PriorityMatrixPage() {
  const matrix = useQuery({
    queryKey: ["priority-matrix"],
    queryFn: ({ signal }) => fetchPriorityMatrix(signal),
  });
  if (matrix.isError) return <Problems messages={errorMessages(matrix.error)} />;
  if (!matrix.data) return <Loading what="priority matrix" />;
  return <Form cells={matrix.data} />;
}

function Form({ cells }: { cells: PriorityCell[] }) {
  const client = useQueryClient();
  const [edits, setEdits] = useState<Record<string, string>>({});
  const stored = new Map(cells.map((c) => [key(c.criticality, c.severity), c.priority]));
  const changes = Object.entries(edits).filter(([k, p]) => stored.get(k) !== p);
  const save = useMutation({
    mutationFn: async () => {
      let alerts = 0;
      for (const [k, priority] of changes) {
        const [criticality, severity] = k.split(":") as [string, string];
        alerts += (await savePriority({ criticality, severity, priority })).length;
      }
      return alerts;
    },
    onSuccess: () => setEdits({}),
    onSettled: () =>
      Promise.all([
        client.invalidateQueries({ queryKey: ["priority-matrix"] }),
        client.invalidateQueries({ queryKey: ["alerts"] }),
      ]),
  });
  return (
    <>
      <PageHeader
        title="Priority matrix"
        sub="The priority an alert gets from the criticality of the equipment and its severity"
        actions={
          <>
            <HowTo title="Priority matrix">
              P1 needs the fastest response and P4 the slowest. ISA-18.2 advises few alerts of the
              highest priority, so that they stand out: about 5 % of all alerts. A change applies to
              open alerts at once and is kept in the audit log.
            </HowTo>
            <button
              className="btn btn-p"
              type="button"
              disabled={changes.length === 0 || save.isPending}
              onClick={() => save.mutate()}
            >
              Save
            </button>
          </>
        }
      />
      <Problems messages={save.isError ? errorMessages(save.error) : []} />
      <Panel title="Priority by criticality and severity">
        <div className="tw">
          <table className="tb" style={{ maxWidth: 640 }}>
            <thead>
              <tr>
                <th>Equipment criticality</th>
                {SEVERITY.map((s) => (
                  <th key={s.value}>{s.label}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {CRITICALITY.map((c) => (
                <tr key={c.value}>
                  <th scope="row">{c.label}</th>
                  {SEVERITY.map((s) => {
                    const k = key(c.value, s.value);
                    return (
                      <td key={s.value}>
                        <select
                          className="sl"
                          style={{ width: 100 }}
                          aria-label={`Priority of ${s.label.toLowerCase()} on criticality ${c.value}`}
                          value={edits[k] ?? stored.get(k) ?? ""}
                          onChange={(e) => {
                            save.reset();
                            setEdits({ ...edits, [k]: e.target.value });
                          }}
                        >
                          {!stored.has(k) && <option value="">Not set</option>}
                          {["P1", "P2", "P3", "P4"].map((p) => (
                            <option key={p}>{p}</option>
                          ))}
                        </select>
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="sec s13" role="status">
          {save.isSuccess &&
            `Saved. ${save.data === 1 ? "1 open alert has" : `${save.data} open alerts have`} a new priority.`}
        </p>
      </Panel>
    </>
  );
}
