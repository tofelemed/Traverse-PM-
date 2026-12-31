import * as Popover from "@radix-ui/react-popover";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Fragment, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { addObservation, fetchAlert, fetchAllAlerts, unshelveAlerts } from "../../api/alerts";
import { errorMessages } from "../../api/client";
import type { Alert, AlertDetail } from "../../api/types";
import { formatDateTime, formatDuration } from "../../app/format";
import { useCan } from "../../app/permissions";
import { useScope } from "../../app/scope";
import { useMe } from "../../app/session";
import { alertState } from "../../app/words";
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
import { urgencyText } from "../diagnostics/forecastModel";
import { AckDialog, CaseDialog, ShelveDialog } from "./AlertDialogs";
import {
  PRIORITIES,
  SORTS,
  URGENCIES,
  allowed,
  filterQuery,
  isWatchList,
  loadSaved,
  modelText,
  ruleText,
  readFilter,
  storeSaved,
  toApiFilter,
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
  if (!a.forecast_urgency) return "Not run";
  if (a.forecast_urgency === "None") return "No crossing";
  return urgencyText(
    a.forecast_urgency,
    a.forecast_lower_h,
    a.forecast_upper_h,
    a.forecast_median_h,
  );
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
  const watch = isWatchList(filter);
  const quick =
    (params.get("q") as Quick | null) ?? (params.get("tab") === "shelved" ? "shelved" : "all");
  const detailId = params.get("alert") ? Number(params.get("alert")) : null;
  const grouped = params.get("group") !== "off";
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [expanded, setExpanded] = useState<Set<number>>(new Set());
  const [dialog, setDialog] = useState<"ack" | "shelve" | "case" | null>(null);

  const list = useQuery({
    queryKey: ["alerts", "list", filterQuery(filter)],
    queryFn: async ({ signal }) => (await fetchAllAlerts(toApiFilter(filter), signal)).items,
  });
  const inScope = (list.data ?? []).filter((a) => scope.ids === null || scope.ids.has(a.asset_id));
  const needsAck = (a: Alert) =>
    a.state === "Active-Unacknowledged" || a.state === "RTN-Unacknowledged";
  const open = inScope.filter((a) => !a.closed_at);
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

  // Group: the equipment's DI alert (or its most urgent alert) leads; the rest sit under it.
  const groups = (() => {
    const byAsset = new Map<number, Alert[]>();
    quickRows.forEach((a) => byAsset.set(a.asset_id, [...(byAsset.get(a.asset_id) ?? []), a]));
    const out: { lead: Alert; rest: Alert[] }[] = [];
    const seen = new Set<number>();
    quickRows.forEach((a) => {
      if (seen.has(a.asset_id)) return;
      seen.add(a.asset_id);
      const all = byAsset.get(a.asset_id)!;
      const lead = all.find((x) => x.kind === "di") ?? all[0]!;
      out.push({ lead, rest: all.filter((x) => x.id !== lead.id) });
    });
    return out;
  })();

  const selectable = may("alert_actions") || may("manage_cases");
  const chosen = inScope.filter((a) => selected.has(a.id));
  const can = allowed(chosen);
  const oneAsset = chosen.length > 0 && chosen.every((a) => a.asset_id === chosen[0]!.asset_id);
  const unshelve = useMutation({
    mutationFn: () => unshelveAlerts(chosen.map((a) => a.id)),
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
  function toggle(id: number) {
    const next = new Set(selected);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    setSelected(next);
  }

  const chip = (
    key: Quick,
    label: string,
    n: number,
    tone?: "warning" | "danger" | "neutral" | "info",
  ) => ({
    label,
    value: n,
    tone,
    pressed: quick === key,
    onClick: () => setParam("q", quick === key || key === "all" ? null : key),
  });

  const row = (a: Alert, child: boolean, rest: number) => {
    const st = alertState(a.state);
    const isOpen = expanded.has(a.id);
    return (
      <tr key={a.id} className={`${child ? "sub " : ""}${detailId === a.id ? "sel" : ""}`}>
        <td>
          {selectable && (
            <input
              type="checkbox"
              checked={selected.has(a.id)}
              onChange={() => toggle(a.id)}
              aria-label={`Select alert A-${a.id}`}
            />
          )}
        </td>
        <td>
          {!child && rest > 0 && (
            <button
              className="iconbtn"
              type="button"
              aria-expanded={isOpen}
              aria-label={`${isOpen ? "Hide" : "Show"} ${rest} related alerts`}
              onClick={() => {
                const next = new Set(expanded);
                if (isOpen) next.delete(a.id);
                else next.add(a.id);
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
        <td>
          <Pill tone={st.tone}>{stateText(a)}</Pill>
        </td>
        <td>
          <RecordLink to={`/assets/${a.asset_id}?alert=${a.id}`}>{a.asset_code}</RecordLink>
        </td>
        <td>
          {ruleText(a)}
          {a.kind === "sensor" && chattering(a, inScope) && (
            <>
              {" "}
              <Badge tone="warning">Chattering</Badge>
            </>
          )}
        </td>
        <td className="r num">{a.di === null ? "—" : a.di.toFixed(1)}</td>
        <td className="r num">{age(a.raised_at)}</td>
        <td title={urgencyCell(a)}>{urgencyCell(a).split(",")[0]}</td>
        <td>
          {a.case_id ? <RecordLink to={`/cases/${a.case_id}`}>{a.case_number}</RecordLink> : null}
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
            Shape and text carry the state; colour only supports them. Related sensor alerts sit
            under the equipment&apos;s main alert. The equipment opens its analysis on the
            alert&apos;s time window. Opening an alert does not acknowledge it. The watch list holds
            warnings: they need no acknowledgement, close by themselves, and move to Alerts when
            they pass the alert limit.
          </HowTo>
        }
      />
      <Tabs
        label="Alerts or watch list"
        value={watch ? "watch" : "alerts"}
        tabs={[
          { value: "alerts", label: "Alerts" },
          { value: "watch", label: "Watch list" },
        ]}
        onChange={(v) => {
          setSelected(new Set());
          const next = { ...filter, severities: v === "watch" ? ["Warning"] : [] };
          const url = writeFilter(params, next);
          url.delete("q");
          url.delete("alert");
          setParams(url, { replace: true });
        }}
      />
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
      <div className={`alw${detailId ? " det" : ""}`}>
        <section className="pnl" aria-label="Alert queue">
          {chosen.length > 0 ? (
            <div className="fbar batch" role="group" aria-label="Actions for the selected alerts">
              <b className="num">{chosen.length} selected</b>
              {!watch && may("alert_actions") && (
                <button
                  className="btn btn-s"
                  type="button"
                  disabled={!can.ack}
                  onClick={() => setDialog("ack")}
                >
                  Acknowledge
                </button>
              )}
              {may("alert_actions") && (
                <>
                  <button
                    className="btn btn-s"
                    type="button"
                    disabled={!can.shelve}
                    onClick={() => setDialog("shelve")}
                  >
                    Shelve
                  </button>
                  <button
                    className="btn btn-s"
                    type="button"
                    disabled={!can.unshelve || unshelve.isPending}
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
                  disabled={!oneAsset}
                  title={
                    chosen.length && !oneAsset ? "A case covers alerts of one equipment" : undefined
                  }
                  onClick={() => setDialog("case")}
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
              onClear={
                (filter.states.length > 0 ||
                  filter.priorities.length > 0 ||
                  filter.urgencies.length > 0 ||
                  filter.kind ||
                  filter.hasCase) &&
                (() =>
                  setFilter({
                    states: [],
                    priorities: [],
                    urgencies: [],
                    kind: null,
                    hasCase: null,
                  }))
              }
              end={
                <>
                  <Count shown={quickRows.length} what={watch ? "warnings" : "alerts"} />
                  <ViewMenu
                    filter={filter}
                    grouped={grouped}
                    onClosed={(v) => setFilter({ closed: v })}
                    onGrouped={(v) => setParam("group", v ? null : "off")}
                    onOpen={(query) => setParams(new URLSearchParams(query), { replace: true })}
                  />
                </>
              }
            >
              <FilterSelect
                label="State"
                all="All open"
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
              <FilterSelect
                label="Sort"
                all={null}
                value={filter.sort}
                options={SORTS.map(([value, label]) => ({ value, label }))}
                onChange={(v) => setFilter({ sort: v as ListFilter["sort"] })}
              />
            </FilterBar>
          )}
          <div className="tw">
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
                  <th className="r">DI&nbsp;%</th>
                  <th className="r">Age</th>
                  <th>Urgency</th>
                  <th>Case</th>
                  <th>
                    <span className="sr">Details</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {grouped
                  ? groups.map((g) => (
                      <Fragment key={g.lead.id}>
                        {row(g.lead, false, g.rest.length)}
                        {expanded.has(g.lead.id) && g.rest.map((a) => row(a, true, 0))}
                      </Fragment>
                    ))
                  : quickRows.map((a) => row(a, false, 0))}
              </tbody>
            </table>
            {list.isPending && <p className="sec s13">Loading…</p>}
            {list.isSuccess && quickRows.length === 0 && (
              <Empty>No {watch ? "warnings" : "alerts"} match these filters.</Empty>
            )}
          </div>
        </section>
        {detailId && (
          <AlertInspector
            id={detailId}
            onClose={() => setParam("alert", null)}
            onAck={(a) => {
              setSelected(new Set([a.id]));
              setDialog("ack");
            }}
            onShelve={(a) => {
              setSelected(new Set([a.id]));
              setDialog("shelve");
            }}
            onCase={(a) => {
              setSelected(new Set([a.id]));
              setDialog("case");
            }}
          />
        )}
      </div>
      {dialog === "ack" && (
        <AckDialog
          alerts={chosen}
          onClose={(done) => {
            setDialog(null);
            if (done) setSelected(new Set());
          }}
        />
      )}
      {dialog === "shelve" && (
        <ShelveDialog
          alerts={chosen}
          onClose={(done) => {
            setDialog(null);
            if (done) setSelected(new Set());
          }}
        />
      )}
      {dialog === "case" && chosen[0] && (
        <CaseDialog
          alerts={chosen}
          assetId={chosen[0].asset_id}
          assetLabel={chosen[0].asset_code}
          onClose={(done) => {
            setDialog(null);
            if (done) setSelected(new Set());
          }}
        />
      )}
    </>
  );
}

/** How the list is shown, and the filters this user saved. */
function ViewMenu({
  filter,
  grouped,
  onClosed,
  onGrouped,
  onOpen,
}: {
  filter: ListFilter;
  grouped: boolean;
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
};

function historyText(h: AlertDetail["history"][number]): string {
  if (h.action === "observation")
    return `Observation by ${h.user ?? "System"}: "${h.comment ?? ""}"`;
  const what = HISTORY[h.action] ?? h.action;
  const states = h.from_state
    ? `${alertState(h.from_state).label.toLowerCase()} to ${alertState(h.to_state).label.toLowerCase()}`
    : alertState(h.to_state).label.toLowerCase();
  const who = h.user ?? "System";
  return `${what}: ${states}. ${h.priority} ${h.severity.toLowerCase()}. ${who}${h.comment ? `: "${h.comment}"` : "."}`;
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
        placeholder="What you saw or heard at the equipment"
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
}: {
  id: number;
  onClose: () => void;
  onAck: (a: Alert) => void;
  onShelve: (a: Alert) => void;
  onCase: (a: Alert) => void;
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
  const can = a ? allowed([a]) : null;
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
        <p className="sec s13">{detail.isError ? detail.error.message : "Loading…"}</p>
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
            <dd>{formatDateTime(new Date(a.raised_at))}</dd>
            {a.shelve_reason && (
              <>
                <dt>Shelved because</dt>
                <dd>{a.shelve_reason}</dd>
              </>
            )}
          </dl>
          <div className="acts" style={{ margin: "12px 0" }}>
            {may("alert_actions") && (
              <>
                <button
                  className="btn btn-s btn-sm"
                  type="button"
                  disabled={!can?.ack}
                  onClick={() => onAck(a)}
                >
                  Acknowledge
                </button>
                <button
                  className="btn btn-s btn-sm"
                  type="button"
                  disabled={!can?.shelve}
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
              may("manage_cases") && (
                <button
                  className="btn btn-p btn-sm"
                  type="button"
                  disabled={!!a.closed_at}
                  onClick={() => onCase(a)}
                >
                  Create case
                </button>
              )
            )}
          </div>
          <span className="cap">Based on</span>
          <p className="s13" style={{ margin: "4px 0 8px" }}>
            Cycle {trace.cycle ? formatDateTime(new Date(trace.cycle)) : "—"}:{" "}
            {trace.rule?.kind === "di" ? "Deviation Index" : `|z| of ${a.tag ?? "the sensor"}`}{" "}
            {typeof trace.value === "number" ? trace.value.toFixed(1) : "—"} against warning{" "}
            {trace.rule?.warning ?? "—"} and alert {trace.rule?.alert ?? "—"}. Deviation{" "}
            {typeof trace.di === "number" ? `${trace.di.toFixed(1)} %` : "—"}, health{" "}
            {typeof trace.health === "number" ? Math.round(trace.health) : "—"}.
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
                  <span className="mono grow">{tag}</span>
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
