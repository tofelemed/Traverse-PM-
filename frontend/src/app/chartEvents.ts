import type { CaseSummary } from "../api/cases";
import type { Maintenance } from "../api/maintenance";
import type { Alert, ModelDetail } from "../api/types";
import type { ChartEvent } from "../components/chartModel";
import { MAINTENANCE_LABEL } from "./maintenance";
import { OUTCOME_LABEL, shortTag } from "./words";

const at = (iso: string | null | undefined) => (iso ? Date.parse(iso) : null);

function alertTitle(a: Alert): string {
  const what = a.kind === "sensor" && a.tag ? shortTag(a.tag) : "Deviation Index";
  return `A-${a.id} ${what}`;
}

/**
 * What happened to one equipment, as chart events: each alert from raised to cleared (an
 * open one runs to `now`), its acknowledgement and return to normal, each case opened and
 * closed, its maintenance, and the model version in service.
 */
export function chartEvents({
  alerts = [],
  cases = [],
  maintenance = [],
  model,
  now,
}: {
  alerts?: Alert[];
  cases?: CaseSummary[];
  maintenance?: Maintenance[];
  model?: ModelDetail;
  now: number;
}): ChartEvent[] {
  const out: ChartEvent[] = [];
  for (const a of alerts) {
    const raised = at(a.raised_at);
    if (raised === null) continue;
    const cleared = at(a.cleared_at);
    const detail = [a.priority, a.case_number ? `in case ${a.case_number}` : null]
      .filter(Boolean)
      .join(", ");
    out.push({
      t: raised,
      until: cleared ?? (a.closed_at ? (at(a.closed_at) ?? now) : now),
      kind: a.severity === "Alert" ? "alert" : "warning",
      title: alertTitle(a),
      detail: detail || undefined,
      href: `/alerts?alert=${a.id}`,
    });
    const acked = at(a.ack_at);
    if (acked !== null)
      out.push({
        t: acked,
        kind: "ack",
        title: alertTitle(a),
        href: `/alerts?alert=${a.id}`,
      });
    if (cleared !== null)
      out.push({
        t: cleared,
        kind: "cleared",
        title: alertTitle(a),
        detail: `after ${Math.max(1, Math.round((cleared - raised) / 3_600_000))} h`,
        href: `/alerts?alert=${a.id}`,
      });
  }
  for (const c of cases) {
    const opened = at(c.created_at);
    if (opened !== null)
      out.push({
        t: opened,
        kind: "case-open",
        title: `${c.number} ${c.title}`,
        detail: [c.priority, c.assignee].filter(Boolean).join(", ") || undefined,
        href: `/cases/${c.id}`,
      });
    const closed = at(c.closed_at);
    if (closed !== null)
      out.push({
        t: closed,
        kind: "case-closed",
        title: `${c.number} ${c.title}`,
        detail: c.outcome ? OUTCOME_LABEL[c.outcome] : undefined,
        href: `/cases/${c.id}`,
      });
  }
  for (const w of maintenance) {
    const began = at(w.start_at);
    if (began === null) continue;
    out.push({
      t: began,
      until: at(w.end_at) ?? now,
      kind: "maintenance",
      title: MAINTENANCE_LABEL[w.kind],
      detail: w.description || undefined,
    });
  }
  for (const v of model?.versions ?? []) {
    const changed = at(v.status_changed_at);
    if (v.status === "Deployed" && changed !== null)
      out.push({
        t: changed,
        kind: "deploy",
        title: `${model?.name ?? "Model"} version ${v.version}`,
        detail: v.algorithm.toUpperCase(),
        href: `/models/${model?.id}/versions/${v.version}`,
      });
  }
  return out.sort((a, b) => a.t - b.t);
}
