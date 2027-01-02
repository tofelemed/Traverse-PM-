import * as Popover from "@radix-ui/react-popover";
import {
  keepPreviousData,
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { Fragment, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import {
  addObservation,
  fetchAlert,
  fetchAlerts,
  fetchAllAlerts,
  unshelveAlerts,
} from "../../api/alerts";
import { errorMessages } from "../../api/client";
import type { Alert, AlertDetail } from "../../api/types";
import { formatDateTime, formatRecorded, formatDuration } from "../../app/format";
import { useCan } from "../../app/permissions";
import { useScope } from "../../app/scope";
import { useMe } from "../../app/session";
import { JUDGEMENT_LABEL, alertState, shortTag } from "../../app/words";
import { ScoringStale } from "../../components/ScoringStale";
import { Reads } from "../../components/Reads";
import { ShowMore } from "../../components/ShowMore";
import { valueText } from "../../components/chartModel";
import { known } from "../../components/readState";
import {
  Badge,
  Empty,
  HowTo,
  Icon,
  ICONS,
  RecordLink,
  Kpis,
  PageHeader,
  Pill,
  Problems,
  Tabs,
} from "../../components/ui";
import { Count, FilterBar, FilterCheck, FilterSelect } from "../../components/filters";
import { oldForecast, urgencyText } from "../diagnostics/forecastModel";
import { AckDialog, CaseDialog, JudgeDialog, ShelveDialog } from "./AlertDialogs";
import { ToJudge } from "./ToJudge";
import {
  PRIORITIES,
  SORTS,
  URGENCIES,
  applicable,
  closedFilter,
  filterQuery,
  groupByEquipment,
  soonestLimit,
  isWatchList,
  loadSaved,
  modelText,
  needsAck,
  ruleText,
  readFilter,
  storeSaved,
  toApiFilter,
  wantsClosed,
  writeFilter,
  type ListFilter,
} from "./alertsModel";

const STATE_OPTIONS = [
  { value: "Active-Unacknowledged", label: "Unacknowledged" },
  { value: "Active-Acknowledged", label: "Acknowledged" },
  { value: "RTN-Unacknowledged", label: "Returned" },
  { value: "Shelved", label: "Shelved" },
  { value: "Out of service", label: "Out of service" },
];

const NO_FILTER = { states: [], priorities: [], urgencies: [], kind: null, hasCase: null };

const ONLY_ACTIVE = "Only an active alert can be shelved";

type Quick = "all" | "unack" | "p1" | "shelved" | "case";

function age(from: string): string {
  return formatDuration(Date.now() - Date.parse(from));
}

function stateText(a: Alert): string {
  if (a.severity === "Warning" && a.state.startsWith("Active")) return "Active"; // never acknowledged
  if (a.state === "Shelved" && a.shelved_until)
    return `Shelved, ${formatDuration(Date.parse(a.shelved_until) - Date.now())} left`;
  return alertState(a.state).label;
}

function urgencyCell(a: Alert): string {
  if (a.held_until) return "—"; // no limit comes nearer while the equipment is out
  if (!a.forecast_urgency) return "No forecast";
  if (a.forecast_urgency === "None") return "No crossing";
  const left = urgencyText(
    a.forecast_urgency,
    a.forecast_lower_h,
    a.forecast_upper_h,
    a.forecast_median_h,
  );
  return [left, oldForecast(a.forecast_at)].filter(Boolean).join(", ");
}

/** A sensor alert that re-raised three or more times in a day is chattering (ISA-18.2). */
function chattering(a: Alert, all: readonly Alert[]): boolean {
  const day = Date.parse(a.raised_at) - 86_400_000;
  return (
    all.filter(
      (b) => b.model_id === a.model_id && b.tag_id === a.tag_id && Date.parse(b.raised_at) > day,
    ).length >= 3
  );
}

export function AlertsPage() {
  const scope = useScope();
  const may = useCan();
  const client = useQueryClient();
  const [params, setParams] = useSearchParams();
  const filter = readFilter(params);
  const judging = params.get("view") === "judge";
  const watch = !judging && isWatchList(filter);
  const quick =
    (params.get("q") as Quick | null) ?? (params.get("tab") === "shelved" ? "shelved" : "all");
  const detailId = params.get("alert") ? Number(params.get("alert")) : null;
  const grouped = params.get("group") !== "off";
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [expanded, setExpanded] = useState<Set<number>>(new Set());
  // The alerts a dialog is about: of the selection, or the one whose details are open, which
  // need not be in the list.
  const [dialog, setDialog] = useState<{
    what: "ack" | "shelve" | "case";
    alerts: readonly Alert[];
  } | null>(null);
  const [toJudge, setToJudge] = useState<Alert | null>(null);

  const list = useQuery({
    queryKey: ["alerts", "list", filterQuery(filter)],
    queryFn: ({ signal }) => fetchAllAlerts(toApiFilter(filter), signal),
    placeholderData: keepPreviousData,
  });
  // Closed alerts pile up for years: they come after the open ones, a page at a time.
  const past = useInfiniteQuery({
    queryKey: ["alerts", "closed", filterQuery(filter)],
    queryFn: ({ pageParam, signal }) =>
      fetchAlerts({ ...closedFilter(filter), cursor: pageParam, limit: 200 }, signal),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next_cursor,
    placeholderData: keepPreviousData,
    enabled: !judging && wantsClosed(filter),
  });
  const closed = wantsClosed(filter) ? (past.data?.pages.flatMap((p) => p.items) ?? []) : [];
  const inScope = [...(list.data?.items ?? []), ...closed].filter(
    (a) => scope.ids === null || scope.ids.has(a.asset_id),
  );
  // The cards count the whole list; the filters below them narrow only the table.
  const { scope: equipment, severities } = filter;
  const whole = { ...readFilter(new URLSearchParams()), scope: equipment, severities };
  const all = useQuery({
    queryKey: ["alerts", "list", filterQuery(whole)],
    queryFn: ({ signal }) => fetchAllAlerts(toApiFilter(whole), signal),
    placeholderData: keepPreviousData,
  });
  const open = (all.data?.items ?? []).filter(
    (a) => !a.closed_at && (scope.ids === null || scope.ids.has(a.asset_id)),
  );
  const quickRows = inScope.filter((a) => {
    switch (quick) {
      case "unack":
        return needsAck(a);
      case "p1":
        return a.priority === "P1";
      case "shelved":
        return a.state === "Shelved";
      case "case":
        return !!a.case_id;
      default:
        return true;
    }
  });

  const groups = groupByEquipment(quickRows);

  const selectable = may("alert_actions") || may("manage_cases");
  const chosen = quickRows.filter((a) => selected.has(a.id)); // never one that is not in sight
  const can = applicable(chosen);
  const caseFor = chosen.filter((a) => !a.case_id);
  const oneAsset = chosen.length > 0 && chosen.every((a) => a.asset_id === chosen[0]!.asset_id);
  const unshelve = useMutation({
    mutationFn: () => unshelveAlerts(can.unshelve.map((a) => a.id)),
    onSuccess: () => {
      setSelected(new Set());
      void client.invalidateQueries({ queryKey: ["alerts"] });
    },
  });

  function setFilter(next: Partial<ListFilter>) {
    setParams(writeFilter(params, { ...filter, ...next }), { replace: true });
  }
  function setParam(key: string, value: string | null) {
    if (value === null) params.delete(key);
    else params.set(key, value);
    setParams(params, { replace: true });
  }
  function closeDialog(done: boolean) {
    setDialog(null);
    if (done) setSelected(new Set());
  }
  function toggle(alerts: readonly Alert[]) {
    const next = new Set(selected);
    const all = alerts.every((a) => next.has(a.id));
    alerts.forEach((a) => (all ? next.delete(a.id) : next.add(a.id)));
    setSelected(next);
  }

  const filtered =
    filter.states.length > 0 ||
    filter.priorities.length > 0 ||
    filter.urgencies.length > 0 ||
    filter.kind !== null ||
    filter.hasCase !== null;
  const chip = (
    key: Quick,
    label: string,
    n: number,
    tone?: "warning" | "danger" | "neutral" | "info",
  ) => ({
    label,
    value: known(all, n),
    tone,
    pressed: quick === key && (key !== "all" || !(filtered || filter.closed)),
    onClick: () => {
      setSelected(new Set());
      if (key !== "all") return setParam("q", quick === key ? null : key);
      const url = writeFilter(params, { ...filter, ...NO_FILTER, closed: false });
      url.delete("q");
      url.delete("tab");
      setParams(url, { replace: true });
    },
  });

  const row = (a: Alert, child: boolean, rest: readonly Alert[] = []) => {
    const st = alertState(a.state);
    const isOpen = expanded.has(a.asset_id);
    // A closed group is selected as a whole: its other alerts are not in sight.
    const picks = isOpen ? [a] : [a, ...rest];
    const urgency = urgencyCell(soonestLimit(picks));
    const inCase = picks.find((p) => p.case_id);
    return (
      <tr key={a.id} className={`${child ? "sub " : ""}${detailId === a.id ? "sel" : ""}`}>
        <td>
          {selectable && (
            <input
              type="checkbox"
              checked={picks.every((p) => selected.has(p.id))}
              onChange={() => toggle(picks)}
              aria-label={
                picks.length > 1
                  ? `Select the ${picks.length} alerts of ${a.asset_code}`
                  : `Select alert A-${a.id}`
              }
            />
          )}
        </td>
        <td>
          {!child && rest.length > 0 && (
            <button
              className="iconbtn"
              type="button"
              aria-expanded={isOpen}
              aria-label={`${isOpen ? "Hide" : "Show"} ${rest.length} related alerts`}
              onClick={() => {
                const next = new Set(expanded);
                if (isOpen) next.delete(a.asset_id);
                else next.add(a.asset_id);
                setExpanded(next);
              }}
            >
              <Icon d={isOpen ? "M6 9l6 6 6-6" : "M9 6l6 6-6 6"} size={16} />
            </button>
          )}
        </td>
        <td>
          <Badge>{a.priority ?? "—"}</Badge>
        </td>
        <td className="nm">
          <Pill tone={st.tone}>{stateText(a)}</Pill>
          {a.held_until && (
            <>
              {" "}
              <Badge>Held</Badge>
            </>
          )}
        </td>
        <td>
          <RecordLink to={`/assets/${a.asset_id}?alert=${a.id}`}>{a.asset_code}</RecordLink>
        </td>
        <td className="nm">
          {ruleText(a)}
          {rest.length > 0 && !isOpen && <span className="meta"> +{rest.length}</span>}
          {a.kind === "sensor" && chattering(a, inScope) && (
            <>
              {" "}
              <Badge tone="warning">Chattering</Badge>
            </>
          )}
        </td>
        <td className="r num only-wide">{a.di === null ? "—" : a.di.toFixed(1)}</td>
        <td className="r num">{age(a.raised_at)}</td>
        <td title={urgency}>{urgency.split(",")[0]}</td>
        <td className="only-wide">
          {inCase && <RecordLink to={`/cases/${inCase.case_id}`}>{inCase.case_number}</RecordLink>}
        </td>
        <td className="r">
          <button
            className="iconbtn"
            type="button"
            aria-label={`Details of alert A-${a.id}`}
            title="Details"
            onClick={() => setParam("alert", String(a.id))}
          >
            <Icon d="M9 6l6 6-6 6" size={16} />
          </button>
        </td>
      </tr>
    );
  };

  return (
    <>
      <PageHeader
        title="Alerts"
        actions={
          <HowTo title="How to read this view">
            Each row shows the most urgent alert of its equipment, +2 the others under it, with the
            soonest limit of them all. Opening an alert does not acknowledge it. Warnings are on the
            watch list and close by themselves. Judging an alert that has ended tells the
            false-alert rate what it was.
          </HowTo>
        }
      />
      <ScoringStale />
      <Tabs
        label="Alert lists"
        value={judging ? "judge" : watch ? "watch" : "alerts"}
        tabs={[
          { value: "alerts", label: "Alerts" },
          { value: "watch", label: "Watch list" },
          ...(may("alert_actions") ? [{ value: "judge" as const, label: "To judge" }] : []),
        ]}
        onChange={(v) => {
          setSelected(new Set());
          const next = { ...filter, severities: v === "watch" ? ["Warning"] : [] };
          const url = writeFilter(params, next);
          url.delete("q");
          url.delete("alert");
          url.delete("view");
          if (v === "judge") url.set("view", "judge");
          setParams(url, { replace: true });
        }}
      />
      {!judging && (
        <Kpis
          label="Alert filters"
          items={[
            chip("all", watch ? "Open warnings" : "Open alerts", open.length),
            ...(watch
              ? []
              : [chip("unack", "Unacknowledged", open.filter(needsAck).length, "warning")]),
            chip("p1", "Priority 1", open.filter((a) => a.priority === "P1").length, "danger"),
            chip("shelved", "Shelved", open.filter((a) => a.state === "Shelved").length, "neutral"),
            chip("case", "With a case", open.filter((a) => !!a.case_id).length, "info"),
          ]}
        />
      )}
      <div className={`alw${detailId ? " det" : ""}`}>
        {judging ? (
          <ToJudge key={scope.node?.code} onDetails={(id) => setParam("alert", String(id))} />
        ) : (
          <section className="pnl" aria-label="Alert queue">
            {chosen.length > 0 ? (
              <div className="fbar batch" role="group" aria-label="Actions for the selected alerts">
                <b className="num">{chosen.length} selected</b>
                {!watch && may("alert_actions") && (
                  <button
                    className="btn btn-s"
                    type="button"
                    disabled={!can.ack.length}
                    onClick={() => setDialog({ what: "ack", alerts: can.ack })}
                  >
                    Acknowledge
                  </button>
                )}
                {may("alert_actions") && (
                  <>
                    <button
                      className="btn btn-s"
                      type="button"
                      disabled={!can.shelve.length}
                      title={can.shelve.length ? undefined : ONLY_ACTIVE}
                      onClick={() => setDialog({ what: "shelve", alerts: can.shelve })}
                    >
                      Shelve
                    </button>
                    <button
                      className="btn btn-s"
                      type="button"
                      disabled={!can.unshelve.length || unshelve.isPending}
                      onClick={() => unshelve.mutate()}
                    >
                      Unshelve
                    </button>
                  </>
                )}
                {may("manage_cases") && (
                  <button
                    className="btn btn-p"
                    type="button"
                    disabled={!oneAsset || !caseFor.length}
                    title={
                      chosen.length && !oneAsset
                        ? "A case covers alerts of one equipment"
                        : undefined
                    }
                    onClick={() => setDialog({ what: "case", alerts: caseFor })}
                  >
                    Create case
                  </button>
                )}
                <button className="btn btn-g" type="button" onClick={() => setSelected(new Set())}>
                  Cancel
                </button>
              </div>
            ) : (
              <FilterBar
                onClear={filtered && (() => setFilter(NO_FILTER))}
                end={
                  <>
                    <Count
                      shown={known(list, quickRows.length)}
                      what={watch ? "warnings" : "alerts"}
                    />
                    <ViewMenu
                      filter={filter}
                      grouped={grouped}
                      onSort={(v) => setFilter({ sort: v })}
                      onClosed={(v) => setFilter({ closed: v })}
                      onGrouped={(v) => setParam("group", v ? null : "off")}
                      onOpen={(query) => setParams(new URLSearchParams(query), { replace: true })}
                    />
                  </>
                }
              >
                <FilterSelect
                  label="State"
                  all="Open"
                  value={filter.states[0] ?? ""}
                  options={STATE_OPTIONS}
                  onChange={(v) => setFilter({ states: v ? [v] : [] })}
                />
                <FilterSelect
                  label="Priority"
                  value={filter.priorities[0] ?? ""}
                  options={PRIORITIES}
                  onChange={(v) => setFilter({ priorities: v ? [v] : [] })}
                />
                <FilterSelect
                  label="Rule"
                  value={filter.kind ?? ""}
                  options={[
                    { value: "di", label: "Deviation" },
                    { value: "sensor", label: "Sensor |z|" },
                  ]}
                  onChange={(v) => setFilter({ kind: (v || null) as ListFilter["kind"] })}
                />
                <FilterSelect
                  label="Urgency"
                  value={filter.urgencies[0] ?? ""}
                  options={URGENCIES}
                  onChange={(v) => setFilter({ urgencies: v ? [v] : [] })}
                />
                <FilterSelect
                  label="Case"
                  value={filter.hasCase ?? ""}
                  options={[
                    { value: "yes", label: "With case" },
                    { value: "no", label: "No case" },
                  ]}
                  onChange={(v) => setFilter({ hasCase: (v || null) as ListFilter["hasCase"] })}
                />
              </FilterBar>
            )}
            <Reads of={wantsClosed(filter) ? [list, past, scope.read] : [list, scope.read]}>
              <div className={`tw${list.isPlaceholderData ? " busy" : ""}`}>
                <table className="tb">
                  <thead>
                    <tr>
                      <th style={{ width: 32 }}>
                        <span className="sr">Select</span>
                      </th>
                      <th style={{ width: 32 }}>
                        <span className="sr">Expand</span>
                      </th>
                      <th>Priority</th>
                      <th>State</th>
                      <th>Equipment</th>
                      <th>Rule</th>
                      <th className="r only-wide">DI&nbsp;%</th>
                      <th className="r">Age</th>
                      <th>Urgency</th>
                      <th className="only-wide">Case</th>
                      <th>
                        <span className="sr">Details</span>
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {grouped
                      ? groups.map((g) => (
                          <Fragment key={g.lead.id}>
                            {row(g.lead, false, g.rest)}
                            {expanded.has(g.lead.asset_id) && g.rest.map((a) => row(a, true))}
                          </Fragment>
                        ))
                      : quickRows.map((a) => row(a, false))}
                  </tbody>
                </table>
                {quickRows.length === 0 && (
                  <Empty>No {watch ? "warnings" : "alerts"} match these filters.</Empty>
                )}
              </div>
              {wantsClosed(filter) && past.hasNextPage && (
                <ShowMore
                  shown={quickRows.length}
                  pending={past.isFetchingNextPage}
                  onClick={() => void past.fetchNextPage()}
                />
              )}
            </Reads>
          </section>
        )}
        {detailId && (
          <AlertInspector
            id={detailId}
            onClose={() => setParam("alert", null)}
            onAck={(a) => setDialog({ what: "ack", alerts: [a] })}
            onShelve={(a) => setDialog({ what: "shelve", alerts: [a] })}
            onCase={(a) => setDialog({ what: "case", alerts: [a] })}
            onJudge={setToJudge}
          />
        )}
      </div>
      {toJudge && <JudgeDialog alerts={[toJudge]} onClose={() => setToJudge(null)} />}
      {dialog?.what === "ack" && <AckDialog alerts={dialog.alerts} onClose={closeDialog} />}
      {dialog?.what === "shelve" && <ShelveDialog alerts={dialog.alerts} onClose={closeDialog} />}
      {dialog?.what === "case" && dialog.alerts[0] && (
        <CaseDialog
          alerts={dialog.alerts}
          assetId={dialog.alerts[0].asset_id}
          assetLabel={dialog.alerts[0].asset_code}
          onClose={closeDialog}
        />
      )}
    </>
  );
}

/** How the list is shown, and the filters this user saved. */
function ViewMenu({
  filter,
  grouped,
  onSort,
  onClosed,
  onGrouped,
  onOpen,
}: {
  filter: ListFilter;
  grouped: boolean;
  onSort: (value: ListFilter["sort"]) => void;
  onClosed: (value: boolean) => void;
  onGrouped: (value: boolean) => void;
  onOpen: (query: string) => void;
}) {
  const user = useMe().data?.username ?? "";
  const [saved, setSaved] = useState(() => loadSaved(user));
  const [name, setName] = useState("");
  return (
    <Popover.Root>
      <Popover.Trigger className="btn btn-s">
        View
        <Icon d="M6 9l6 6 6-6" size={16} />
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content className="tt" aria-label="View" align="end" sideOffset={4}>
          <FilterSelect
            label="Sort"
            wide="mid"
            all={null}
            value={filter.sort}
            options={SORTS.map(([value, label]) => ({ value, label }))}
            onChange={(v) => onSort(v as ListFilter["sort"])}
          />
          <FilterCheck label="Group by equipment" checked={grouped} onChange={onGrouped} />
          <FilterCheck label="Include closed" checked={filter.closed} onChange={onClosed} />
          {saved.length > 0 && <b>Saved filters</b>}
          {saved.map((f) => (
            <Popover.Close key={f.name} asChild>
              <button className="btn btn-g" type="button" onClick={() => onOpen(f.query)}>
                {f.name}
              </button>
            </Popover.Close>
          ))}
          <form
            style={{ display: "flex", gap: 6 }}
            onSubmit={(e) => {
              e.preventDefault();
              if (!name.trim()) return;
              const next = [
                ...saved.filter((f) => f.name !== name.trim()),
                { name: name.trim(), query: filterQuery(filter) },
              ];
              storeSaved(user, next);
              setSaved(next);
              setName("");
            }}
          >
            <input
              className="in grow"
              style={{ minWidth: 0 }}
              aria-label="Name for these filters"
              placeholder="Name for these filters"
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
            <button className="btn btn-s" type="submit" disabled={!name.trim()}>
              Save
            </button>
          </form>
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}

interface Trace {
  cycle?: string;
  di?: number;
  health?: number;
  value?: number;
  rule?: { kind?: string; warning?: number; alert?: number };
  limit?: { source: string; text: string }; // when a limit beside the model raised it
  inputs?: Record<
    string,
    { dq?: string; value?: number | null; usable?: boolean; z?: number | null }
  >;
}

const HISTORY: Record<string, string> = {
  raise: "Raised",
  escalate: "Escalated",
  clear: "Condition cleared",
  acknowledge: "Acknowledged",
  shelve: "Shelved",
  unshelve_active: "Shelf ended, still active",
  unshelve_normal: "Shelf ended, closed",
  out_of_service: "Out of service",
  return_to_service: "Back in service",
  warning_over: "Back to normal, closed",
  observation: "Observation",
  rule_removed: "Closed: rule removed or switched off",
  judge: "Judged",
};

function historyText(h: AlertDetail["history"][number]): string {
  if (h.action === "observation")
    return `Observation by ${h.user ?? "System"}: "${h.comment ?? ""}"`;
  const what = HISTORY[h.action] ?? h.action;
  const who = h.user ? ` by ${h.user}` : "";
  if (h.user && h.action.startsWith("unshelve_"))
    return `Unshelved by ${h.user}, ${h.action === "unshelve_active" ? "still active" : "closed"}`;
  if (h.action === "judge") return `${what}${who}: "${h.comment ?? ""}"`;
  return `${what}${who}, ${h.priority} ${h.severity.toLowerCase()}${h.comment ? `: "${h.comment}"` : ""}`;
}

/** What someone saw or heard at the equipment. It does not acknowledge the alert. */
function ObservationForm({ id }: { id: number }) {
  const client = useQueryClient();
  const [text, setText] = useState("");
  const add = useMutation({
    mutationFn: () => addObservation(id, text.trim()),
    onSuccess: () => {
      setText("");
      return client.invalidateQueries({ queryKey: ["alerts", "detail", id] });
    },
  });
  return (
    <form
      style={{ display: "flex", gap: 8, margin: "6px 0" }}
      onSubmit={(e) => {
        e.preventDefault();
        if (text.trim() && !add.isPending) add.mutate();
      }}
    >
      <input
        className="in"
        style={{ flex: 1, minWidth: 0 }}
        aria-label="Observation"
        placeholder="Add an observation"
        maxLength={2000}
        value={text}
        onChange={(e) => setText(e.target.value)}
      />
      <button className="btn btn-s" type="submit" disabled={!text.trim() || add.isPending}>
        Add
      </button>
      {add.isError && <Problems messages={errorMessages(add.error)} />}
    </form>
  );
}

export function AlertInspector({
  id,
  onClose,
  onAck,
  onShelve,
  onCase,
  onJudge,
}: {
  id: number;
  onClose: () => void;
  onAck: (a: Alert) => void;
  onShelve: (a: Alert) => void;
  onCase: (a: Alert) => void;
  onJudge: (a: Alert) => void;
}) {
  const detail = useQuery({
    queryKey: ["alerts", "detail", id],
    queryFn: ({ signal }) => fetchAlert(id, signal),
  });
  const may = useCan();
  const [inputs, setInputs] = useState(false);
  const a = detail.data;
  const trace = (a?.trace ?? {}) as Trace;
  const ins = Object.entries(trace.inputs ?? {});
  const can = a ? applicable([a]) : null;
  // What holds it besides what raised it: a zone passed later, or the model as well.
  const also = (a?.conditions ?? [])
    .filter((c) => (trace.limit ? c.text !== trace.limit.text : c.source !== "model"))
    .map((c) => c.text || "The residual is above the model's limit too");
  const st = a ? alertState(a.state) : null;
  return (
    <aside className="pnl" aria-labelledby="dt-h">
      <div className="pnlh">
        <div className="t">
          <span className="pt" id="dt-h">
            Alert A-{id}
          </span>
          {st && <Pill tone={st.tone}>{st.label}</Pill>}
        </div>
        <button className="iconbtn" type="button" onClick={onClose} aria-label="Close details">
          <Icon d={ICONS.close} />
        </button>
      </div>
      {!a ? (
        <Reads of={[detail]}>{null}</Reads>
      ) : (
        <>
          <dl className="kvs">
            <dt>Equipment</dt>
            <dd>
              <RecordLink to={`/assets/${a.asset_id}?alert=${a.id}`}>{a.asset_code}</RecordLink>
              {a.asset_path
                .split(" / ")
                .slice(0, -1)
                .map((name) => `, ${name}`)}
            </dd>
            <dt>Model and rule</dt>
            <dd>{modelText(a)}</dd>
            <dt>Priority</dt>
            <dd>
              {a.priority ?? "—"}, {a.severity}
            </dd>
            <dt>Raised</dt>
            <dd>{formatRecorded(new Date(a.raised_at))}</dd>
            {a.judgement && (
              <>
                <dt>Judged</dt>
                <dd>{JUDGEMENT_LABEL[a.judgement]}</dd>
              </>
            )}
            {a.held_until && (
              <>
                <dt>Held until</dt>
                <dd>{formatDateTime(new Date(a.held_until))}, planned outage</dd>
              </>
            )}
            {a.shelve_reason && (
              <>
                <dt>Shelved because</dt>
                <dd>{a.shelve_reason}</dd>
              </>
            )}
          </dl>
          <div className="acts" style={{ margin: "12px 0" }}>
            {may("alert_actions") && a.closed_at && a.severity === "Alert" && !a.judging_case && (
              <button
                className={`btn ${a.judgement ? "btn-s" : "btn-p"} btn-sm`}
                type="button"
                onClick={() => onJudge(a)}
              >
                {a.judgement ? "Change judgement" : "Judge"}
              </button>
            )}
            {may("alert_actions") && !a.closed_at && (
              <>
                <button
                  className="btn btn-s btn-sm"
                  type="button"
                  disabled={!can?.ack.length}
                  onClick={() => onAck(a)}
                >
                  Acknowledge
                </button>
                <button
                  className="btn btn-s btn-sm"
                  type="button"
                  disabled={!can?.shelve.length}
                  title={can?.shelve.length ? undefined : ONLY_ACTIVE}
                  onClick={() => onShelve(a)}
                >
                  Shelve
                </button>
              </>
            )}
            {a.case_id ? (
              <Link className="btn btn-s btn-sm" to={`/cases/${a.case_id}`}>
                Open {a.case_number}
              </Link>
            ) : (
              may("manage_cases") &&
              !a.closed_at && (
                <button className="btn btn-p btn-sm" type="button" onClick={() => onCase(a)}>
                  Create case
                </button>
              )
            )}
          </div>
          <span className="cap">Based on</span>
          <p className="s13" style={{ margin: "4px 0 8px" }}>
            {trace.limit
              ? shortTag(a.tag ?? "")
              : trace.rule?.kind === "di"
                ? "Deviation Index"
                : `|z| of ${a.tag ? shortTag(a.tag) : "the sensor"}`}{" "}
            {typeof trace.value !== "number"
              ? "—"
              : trace.limit
                ? valueText(trace.value)
                : trace.value.toFixed(1)}{" "}
            at {trace.cycle ? formatDateTime(new Date(trace.cycle)) : "—"}.{" "}
            {trace.limit
              ? `${trace.limit.text}.`
              : `Limits: warning ${trace.rule?.warning ?? "—"}, alert ${trace.rule?.alert ?? "—"}.`}
            {also.map((text) => ` ${text}.`)}
          </p>
          {ins.length > 0 && (
            <button
              className="btn btn-g btn-sm"
              type="button"
              aria-expanded={inputs}
              onClick={() => setInputs(!inputs)}
              style={{ alignSelf: "flex-start" }}
            >
              {inputs ? "Hide" : "Show"} inputs at that cycle ({ins.length})
            </button>
          )}
          {inputs && (
            <div style={{ margin: "4px 0 8px" }}>
              {ins.map(([tag, v]) => (
                <div key={tag} className="li" style={{ minHeight: 32, padding: "2px 0" }}>
                  <span className="mono grow">{shortTag(tag)}</span>
                  <span className="num s13">{v.value ?? "—"}</span>
                  <span className="meta" style={{ width: 90, textAlign: "right" }}>
                    {v.usable === false ? `not used${v.dq ? `, ${v.dq}` : ""}` : (v.dq ?? "")}
                  </span>
                </div>
              ))}
            </div>
          )}
          <span className="cap" style={{ marginTop: 8 }}>
            History
          </span>
          {may("observe") && <ObservationForm key={a.id} id={a.id} />}
          <ol className="hist" style={{ marginTop: 6 }}>
            {a.history.map((h, i) => (
              <li key={i}>
                <b>{formatDateTime(new Date(h.ts))}</b> {historyText(h)}
              </li>
            ))}
          </ol>
        </>
      )}
    </aside>
  );
}
