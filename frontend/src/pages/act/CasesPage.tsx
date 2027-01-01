import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { fetchCases } from "../../api/cases";
import { formatDateTime } from "../../app/format";
import { useCan } from "../../app/permissions";
import { useScope } from "../../app/scope";
import { caseStatusTone, OUTCOME_LABEL } from "../../app/words";
import { Reads } from "../../components/Reads";
import {
  Count,
  FilterBar,
  FilterCheck,
  FilterSearch,
  FilterSelect,
} from "../../components/filters";
import {
  Badge,
  Empty,
  HowTo,
  Kpis,
  PageHeader,
  Panel,
  Pill,
  RecordLink,
} from "../../components/ui";

const STATUSES = ["Open", "Investigating", "Action required", "Monitoring", "Closed", "Cancelled"];

export function CasesPage() {
  const [now] = useState(() => Date.now());
  const scope = useScope();
  const may = useCan();
  // The filters are in the address, so a filtered list can be bookmarked, sent and returned to.
  const [params, setParams] = useSearchParams();
  const q = params.get("q") ?? "";
  const status = params.get("status") ?? "";
  const priority = params.get("priority") ?? "";
  const outcome = params.get("outcome") ?? "";
  const overdue = params.get("overdue") === "1";
  const mine = params.get("mine") === "1";
  const set = (key: string, value: string) =>
    setParams(
      (now) => {
        if (value) now.set(key, value);
        else now.delete(key);
        return now;
      },
      { replace: true },
    );
  const all = useQuery({
    queryKey: ["cases", "all"],
    queryFn: ({ signal }) => fetchCases({}, signal),
  });
  const filtered = useQuery({
    queryKey: ["cases", "list", mine],
    queryFn: ({ signal }) => fetchCases({ mine }, signal),
    enabled: mine,
  });
  const base = (mine ? filtered.data : all.data) ?? [];
  const inScope = (c: { asset_id: number }) => scope.ids === null || scope.ids.has(c.asset_id);
  const cases = (all.data ?? []).filter(inScope);
  const isOpen = (s: string) => s !== "Closed" && s !== "Cancelled";
  const monthAgo = now - 30 * 86_400_000;
  const closed30 = cases.filter((c) => c.closed_at && Date.parse(c.closed_at) > monthAgo);
  const needle = q.trim().toLowerCase();
  const rows = base.filter(
    (c) =>
      inScope(c) &&
      (!status || c.status === status) &&
      (!priority || c.priority === priority) &&
      (!outcome || c.outcome === outcome) &&
      (!overdue || c.overdue) &&
      (!needle || `${c.number} ${c.title} ${c.asset_code}`.toLowerCase().includes(needle)),
  );

  return (
    <>
      <PageHeader
        title="Cases"
        actions={
          <>
            <HowTo title="How cases work">
              A case collects the alerts of one equipment and freezes the evidence. Assigning it
              starts the investigation; closing it needs an outcome.
            </HowTo>
            {may("manage_cases") && (
              <Link className="btn btn-p" to="/alerts?case=no">
                Create from an alert
              </Link>
            )}
          </>
        }
      />
      <Reads of={[all, scope.read]}>
        <Kpis
          cols={4}
          label="Case totals"
          items={[
            {
              label: "Open cases",
              value: cases.filter((c) => isOpen(c.status)).length,
              tone: "info",
              onClick: () => set("status", ""),
              pressed: false,
            },
            {
              label: "Action required",
              value: cases.filter((c) => c.status === "Action required").length,
              tone: "warning",
              onClick: () => set("status", "Action required"),
              pressed: status === "Action required",
            },
            {
              label: "Overdue",
              value: cases.filter((c) => c.overdue).length,
              tone: "neutral",
              onClick: () => set("overdue", overdue ? "" : "1"),
              pressed: overdue,
            },
            {
              label: "Closed, last 30 days",
              value: closed30.length,
              tone: "success",
              onClick: () => set("status", "Closed"),
              pressed: status === "Closed",
            },
          ]}
        />
        <Panel>
          <FilterBar
            onClear={
              (q || status || priority || outcome || overdue || mine) &&
              (() => setParams({}, { replace: true }))
            }
            end={<Count shown={rows.length} of={cases.length} what="cases" />}
          >
            <FilterSearch placeholder="Search" value={q} onChange={(v) => set("q", v)} />
            <FilterSelect
              label="Status"
              value={status}
              options={STATUSES}
              onChange={(v) => set("status", v)}
            />
            <FilterSelect
              label="Priority"
              value={priority}
              options={["P1", "P2", "P3", "P4"]}
              onChange={(v) => set("priority", v)}
            />
            <FilterSelect
              label="Outcome"
              value={outcome}
              options={Object.entries(OUTCOME_LABEL).map(([value, label]) => ({ value, label }))}
              onChange={(v) => set("outcome", v)}
            />
            <FilterCheck
              label="Overdue"
              checked={overdue}
              onChange={(v) => set("overdue", v ? "1" : "")}
            />
            <FilterCheck
              label="Assigned to me"
              checked={mine}
              onChange={(v) => set("mine", v ? "1" : "")}
            />
          </FilterBar>
          <Reads of={[mine ? filtered : all]} rows={4}>
            <div className="tw">
              <table className="tb">
                <thead>
                  <tr>
                    <th>Case</th>
                    <th>Title</th>
                    <th>Equipment</th>
                    <th>Priority</th>
                    <th>Status</th>
                    <th>Assignee</th>
                    <th>Due</th>
                    <th>Outcome</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((c) => (
                    <tr key={c.id}>
                      <td>
                        <RecordLink to={`/cases/${c.id}`}>{c.number}</RecordLink>
                      </td>
                      <td className="w">{c.title}</td>
                      <td>
                        <RecordLink to={`/assets/${c.asset_id}`}>{c.asset_code}</RecordLink>
                      </td>
                      <td>
                        <Badge>{c.priority}</Badge>
                      </td>
                      <td>
                        <Pill tone={caseStatusTone(c.status, c.outcome)}>{c.status}</Pill>
                      </td>
                      <td>{c.assignee ?? <span className="sec">Unassigned</span>}</td>
                      <td
                        style={
                          c.overdue
                            ? { color: "var(--traverse-status-danger-fg)", fontWeight: 600 }
                            : undefined
                        }
                      >
                        {c.due ? formatDateTime(new Date(`${c.due}T12:00:00`)).slice(0, 6) : "—"}
                        {c.overdue ? ", overdue" : ""}
                      </td>
                      <td>{c.outcome ? OUTCOME_LABEL[c.outcome] : "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {rows.length === 0 && <Empty>No cases match these filters.</Empty>}
            </div>
          </Reads>
        </Panel>
      </Reads>
    </>
  );
}
