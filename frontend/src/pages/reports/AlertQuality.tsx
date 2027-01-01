import { useQuery } from "@tanstack/react-query";
import { type ReactNode, useState } from "react";
import { useNavigate } from "react-router-dom";

import { type AlertQuality, fetchAlertQuality } from "../../api/reports";
import { formatDateTime, formatDuration, nameBeside } from "../../app/format";
import { useCan } from "../../app/permissions";
import { alertState, shortTag } from "../../app/words";
import { RowMenu } from "../../components/RowMenu";
import { Empty, HowTo, Panel, RecordLink, Seg } from "../../components/ui";
import { unread } from "../../components/unread";
import { useFirstRows } from "../../components/useFirstRows";
import { count, percent } from "./reportsModel";

type View = "frequent" | "returning" | "standing";
type Row = AlertQuality[View][number];
interface Column<T> {
  label: string;
  cell: (row: T) => ReactNode;
  figure?: boolean;
}

const at = (iso: string) => formatDateTime(new Date(iso));

const FREQUENT: Column<AlertQuality["frequent"][number]>[] = [
  { label: "Alerts", cell: (r) => r.count, figure: true },
  { label: "Share of all", cell: (r) => percent(r.share), figure: true },
  { label: "Latest", cell: (r) => at(r.last_at) },
];
const RETURNING: Column<AlertQuality["returning"][number]>[] = [
  { label: "Returns in 24 h", cell: (r) => r.returns, figure: true },
  { label: "Latest", cell: (r) => at(r.last_at) },
];
const STANDING: Column<AlertQuality["standing"][number]>[] = [
  {
    label: "Active for",
    cell: (r) => formatDuration(Date.now() - Date.parse(r.since)),
    figure: true,
  },
  { label: "Since", cell: (r) => at(r.since) },
  { label: "State", cell: (r) => alertState(r.state).label },
];

/** Which alerts help nobody: the busiest sources, those that come and go and those that stay
 * (the alarm-system monitoring of ISA-18.2). */
export function AlertQualityPanel({ scope, days }: { scope: string | null; days: number }) {
  const [view, setView] = useState<View>("frequent");
  const found = useQuery({
    queryKey: ["reports", "alert-quality", scope, days],
    queryFn: ({ signal }) => fetchAlertQuality(scope, days, signal),
  });
  const q = found.data;
  return (
    <Panel
      title="Alert quality"
      actions={
        <>
          <HowTo title="Alert quality">
            Frequent: raised twice or more. Come and go: back 3 times or more within 24 hours.
            Standing: active for more than 7 days now, whatever the window.
          </HowTo>
          <Seg
            label="Alerts shown"
            value={view}
            onChange={setView}
            options={[
              { value: "frequent", label: "Frequent" },
              { value: "returning", label: "Come and go" },
              { value: "standing", label: "Standing" },
            ]}
          />
        </>
      }
    >
      {!q ? (
        unread([found], 3)
      ) : view === "frequent" ? (
        <Sources
          key={view}
          caption={`The most frequent sources of ${count(q.alerts, "alert")}`}
          empty={q.alerts ? "No source raised more than one alert." : "No alert in this window."}
          rows={q.frequent.filter((r) => r.count > 1)}
          columns={FREQUENT}
        />
      ) : view === "returning" ? (
        <Sources
          key={view}
          caption="Alerts that come and go"
          empty="No alert came and went."
          rows={q.returning}
          columns={RETURNING}
        />
      ) : (
        <Sources
          key={view}
          caption="Standing alerts"
          empty="No alert has been active for more than 7 days."
          rows={q.standing}
          columns={STANDING}
        />
      )}
    </Panel>
  );
}

function Sources<T extends Row>({
  caption,
  empty,
  rows,
  columns,
}: {
  caption: string;
  empty: string;
  rows: readonly T[];
  columns: readonly Column<T>[];
}) {
  const navigate = useNavigate();
  const engineer = useCan()("models");
  const { shown, more } = useFirstRows(rows, 10);
  if (!rows.length) return <Empty>{empty}</Empty>;
  return (
    <>
      <div className="tw">
        <table className="tb">
          <caption className="sr">{caption}</caption>
          <thead>
            <tr>
              <th>Equipment</th>
              <th>Model and rule</th>
              {columns.map((c) => (
                <th key={c.label} className={c.figure ? "r" : undefined}>
                  {c.label}
                </th>
              ))}
              {engineer && <th aria-label="Actions" />}
            </tr>
          </thead>
          <tbody>
            {shown.map((r) => {
              const rule = r.sensor ? shortTag(r.sensor) : "Deviation Index";
              return (
                <tr key={`${r.model_id} ${r.sensor ?? ""}`}>
                  <td>
                    <RecordLink to={`/assets/${r.asset_id}?alert=${r.alert_id}`}>
                      {r.asset_code}
                    </RecordLink>{" "}
                    <span className="meta">{nameBeside(r.asset_code, r.asset_name)}</span>
                  </td>
                  <td>
                    {rule}{" "}
                    <span className="meta">
                      {r.model}
                      {r.version !== null && ` v${r.version}`}
                    </span>
                  </td>
                  {columns.map((c) => (
                    <td key={c.label} className={c.figure ? "num r" : undefined}>
                      {c.cell(r)}
                    </td>
                  ))}
                  {engineer && (
                    <td className="r">
                      <RowMenu
                        of={`${rule} of ${r.asset_code}`}
                        actions={[
                          r.version !== null && {
                            label: "Alert limits",
                            onSelect: () =>
                              void navigate(`/models/${r.model_id}/versions/${r.version}`),
                          },
                        ]}
                      />
                    </td>
                  )}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {more}
    </>
  );
}
