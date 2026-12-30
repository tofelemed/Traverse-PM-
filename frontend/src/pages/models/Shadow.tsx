import { useQuery } from "@tanstack/react-query";

import { type ShadowReport, fetchShadow } from "../../api/models";
import type { ModelDetail, VersionDetail } from "../../api/types";
import { formatDateTime } from "../../app/format";
import { Panel, Pill } from "../../components/ui";

function useShadow(version: VersionDetail) {
  return useQuery({
    queryKey: ["models", "shadow", version.id],
    queryFn: ({ signal }) => fetchShadow(version.id, signal),
  });
}

function number(value: number): string {
  return value.toLocaleString("en-GB", { maximumFractionDigits: 1 });
}

/** "3.2 of 7 days, 2 alerts" for the deploy step. */
export function ShadowSummary({ version }: { version: VersionDetail }) {
  const { data: r, isPending, isError } = useShadow(version);
  if (isPending) return <>…</>;
  if (isError) return <>Not available</>;
  if (!r) return <>No result yet</>;
  return (
    <>
      {number(r.days)} of {r.recommended_days} recommended days, {alerts(r)}
    </>
  );
}

function alerts(r: ShadowReport): string {
  const n = r.alerts.rules.reduce((sum, rule) => sum + rule.alerts, 0);
  return `${n} ${n === 1 ? "alert" : "alerts"}`;
}

/**
 * Shadow operation: what a version would have done on live data before it is deployed, for
 * the engineer who approves it. The alerts are counted, never raised.
 */
export function ShadowPanel({ model, version }: { model: ModelDetail; version: VersionDetail }) {
  const { data: r, isPending, isError, error } = useShadow(version);
  const waiting = version.status === "Validated";
  if (isPending || (!r && !waiting && !isError)) return null;
  if (isError) {
    return (
      <Panel title="Shadow operation">
        <p role="alert">{error.message}</p>
      </Panel>
    );
  }
  if (!r) {
    return (
      <Panel title="Shadow operation">
        <p>
          v{version.version} is scored on live data once an hour, without alerts or e-mails, until
          it is deployed. The first result appears within about an hour.
        </p>
      </Panel>
    );
  }
  const raised = r.alerts.rules.filter((rule) => rule.alerts > 0);
  return (
    <Panel title="Shadow operation">
      <Pill tone={r.enough ? "info" : "warning"}>
        {r.enough ? "Long enough" : `Under ${r.recommended_days} days`}
      </Pill>
      <table className="tb">
        <caption>v{version.version} on live data, without raising alerts</caption>
        <tbody>
          <tr>
            <th scope="row">Period</th>
            <td>
              {formatDateTime(new Date(r.start))} to {formatDateTime(new Date(r.end))}
            </td>
          </tr>
          <tr>
            <th scope="row">Scored</th>
            <td>
              {number(r.days)} days ({number((100 * r.running) / Math.max(r.cycles, 1))} % of the
              cycles)
            </td>
          </tr>
          <tr>
            <th scope="row">Alerts it would have raised</th>
            <td>
              {alerts(r)} ({number(r.alerts.per_week)} a week)
              {raised.length > 0 &&
                `: ${raised
                  .map((x) => `${x.kind === "di" ? "Deviation Index" : x.source_name} ${x.alerts}`)
                  .join(", ")}`}
            </td>
          </tr>
          <tr>
            <th scope="row">Alerts of the version in service</th>
            <td>
              {model.in_service || r.in_service_alerts ? r.in_service_alerts : "None in service"}
            </td>
          </tr>
        </tbody>
      </table>
      {!r.enough && waiting && (
        <p className="sec">
          At least {r.recommended_days} days of scored cycles are recommended before approval.
        </p>
      )}
    </Panel>
  );
}
