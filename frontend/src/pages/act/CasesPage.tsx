import { keepPreviousData, useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import {
  type CaseStatus,
  type CaseTotals,
  type Outcome,
  fetchCaseTotals,
  fetchCases,
} from "../../api/cases";
import { dayText } from "../../app/format";
import { useCan } from "../../app/permissions";
import { useScope } from "../../app/scope";
import { useDebounced } from "../../app/useDebounced";
import { caseStatusTone, OUTCOME_LABEL } from "../../app/words";
import { Reads } from "../../components/Reads";
import { ShowMore } from "../../components/ShowMore";
import { known } from "../../components/readState";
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

import { ReportFailureDialog } from "./ReportFailure";

const STATUSES: CaseStatus[] = [
  "Open",
  "Investigating",
  "Action required",
  "Monitoring",
  "Closed",
  "Cancelled",
];
const PRIORITIES = ["P1", "P2", "P3", "P4"];
const OUTCOMES = Object.keys(OUTCOME_LABEL) as Outcome[];
const FILTERS = ["q", "status", "priority", "outcome", "overdue", "mine"];

export function CasesPage() {
  const scope = useScope();
  const may = useCan();
  const [reporting, setReporting] = useState(false);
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
  const clear = (...keys: string[]) =>
    setParams(
      (now) => {
        keys.forEach((k) => now.delete(k));
        return now;
      },
      { replace: true },
    );
  const asset = scope.node?.code ?? null;
  const filter = {
    status: STATUSES.find((s) => s === status),
    priority: PRIORITIES.find((p) => p === priority),
    outcome: OUTCOMES.find((o) => o === outcome),
    overdue,
    mine,
    asset,
    q: useDebounced(q.trim(), 250),
  };
  const totals = useQuery({
    queryKey: ["cases", "totals", asset],
    queryFn: ({ signal }) => fetchCaseTotals(asset, signal),
    enabled: !!scope.read.data,
  });
  const list = useInfiniteQuery({
    queryKey: ["cases", "list", filter],
    queryFn: ({ pageParam, signal }) => fetchCases(filter, signal, pageParam),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next_cursor,
    placeholderData: keepPreviousData,
    enabled: !!scope.read.data,
  });
  const rows = list.data?.pages.flatMap((p) => p.items) ?? [];
  const found = list.data?.pages.at(-1)?.total;
  const count = (key: keyof CaseTotals) => totals.data?.[key] ?? "…";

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
              <>
                <button className="btn btn-s" type="button" onClick={() => setReporting(true)}>
                  Report a failure
                </button>
                <Link className="btn btn-p" to="/alerts?case=no">
                  Create from an alert
                </Link>
              </>
            )}
          </>
        }
      />
      <Reads of={[totals, scope.read]}>
        <Kpis
          cols={4}
          label="Case totals"
          items={[
            {
              label: "Open cases",
              value: count("open"),
              tone: "info",
              onClick: () => set("status", ""),
              pressed: false,
            },
            {
              label: "Action required",
              value: count("action_required"),
              tone: "warning",
              onClick: () => set("status", "Action required"),
              pressed: status === "Action required",
            },
            {
              label: "Overdue",
              value: count("overdue"),
              tone: "neutral",
              onClick: () => set("overdue", overdue ? "" : "1"),
              pressed: overdue,
            },
            {
              label: "Closed, last 30 days",
              value: count("closed_30d"),
              tone: "success",
              onClick: () => set("status", "Closed"),
              pressed: status === "Closed",
            },
          ]}
        />
        <Panel>
          <FilterBar
            onClear={FILTERS.some((k) => params.get(k)) && (() => clear(...FILTERS))}
            end={<Count shown={known(list, found ?? 0)} of={totals.data?.total} what="cases" />}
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
              options={PRIORITIES}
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
          <Reads of={[list]} rows={4}>
            <div className={`tw${list.isPlaceholderData ? " busy" : ""}`}>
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
                    <th className="only-wide">Outcome</th>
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
                      <td className="nm">
                        {c.assignee ?? <span className="sec">Unassigned</span>}
                      </td>
                      <td
                        className="nm"
                        style={
                          c.overdue
                            ? { color: "var(--traverse-status-danger-fg)", fontWeight: 600 }
                            : undefined
                        }
                      >
                        {c.due ? dayText(c.due) : "—"}
                        {c.overdue ? ", overdue" : ""}
                      </td>
                      <td className="only-wide">{c.outcome ? OUTCOME_LABEL[c.outcome] : "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {rows.length === 0 && <Empty>No cases match these filters.</Empty>}
            </div>
            {list.hasNextPage && (
              <ShowMore
                shown={rows.length}
                of={found}
                pending={list.isFetchingNextPage}
                onClick={() => void list.fetchNextPage()}
              />
            )}
          </Reads>
        </Panel>
      </Reads>
      {reporting && <ReportFailureDialog onClose={() => setReporting(false)} />}
    </>
  );
}
