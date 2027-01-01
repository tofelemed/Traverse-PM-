import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";

import { fetchAsset } from "../../api/assets";
import {
  type CaseDetail,
  type CaseStatus,
  type Outcome,
  addAction,
  addAttachment,
  addComment,
  addModeTasks,
  attachmentUrl,
  closeCase,
  completeAction,
  fetchCase,
  fetchCasePeople,
  transitionCase,
  updateCase,
} from "../../api/cases";
import { errorMessages } from "../../api/client";
import { fetchLibrary } from "../../api/diagnostics";
import { formatDateTime, fromZoneInput } from "../../app/format";
import { NUMBER_HINT, readNumber } from "../../app/numbers";
import { useCan } from "../../app/permissions";
import { useMe } from "../../app/session";
import { caseStatusTone, OUTCOME_LABEL, alertState, shortTag } from "../../app/words";
import { diZones } from "../../components/chartModel";
import { Chart } from "../../components/Chart";
import {
  Badge,
  Dialog,
  Empty,
  RecordLink,
  PageHeader,
  Panel,
  Pill,
  Problems,
  Tabs,
} from "../../components/ui";
import { unread } from "../../components/unread";
import { UnsavedChanges } from "../../components/UnsavedChanges";
import { timeZoneLabel } from "../../app/timeRange";

const FLOW: CaseStatus[] = ["Open", "Investigating", "Action required", "Monitoring", "Closed"];
/** "Investigating to Action required (automatic). Reason: duplicate". */
function statusChangeText(data: Record<string, unknown>, body: string): string {
  const from = typeof data.from === "string" ? data.from : null;
  const to = typeof data.to === "string" ? data.to : null;
  const move = from && to ? `${from} to ${to}` : (to ?? "");
  const how = data.automatic ? " (automatic)" : "";
  const reason = body.trim() ? `. Reason: ${body.trim()}` : "";
  return `${move}${how}${reason}` || body;
}

function day(d: string | null): string {
  return d ? formatDateTime(new Date(`${d}T12:00:00`)).slice(0, 6) : "no date";
}

/** A change to the case; what it returns replaces the case on screen. */
function useCaseChange(id: number) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (run: () => Promise<CaseDetail>) => run(),
    onSuccess: (c) => {
      client.setQueryData(["cases", id], c);
      void client.invalidateQueries({ queryKey: ["cases"] });
      void client.invalidateQueries({ queryKey: ["alerts"] });
      void client.invalidateQueries({ queryKey: ["fleet"] });
    },
  });
}

type CaseFields = Pick<CaseDetail, "priority" | "assignee_id" | "due" | "work_order">;

/** What is being written in the activity panel. */
interface Entry {
  kind: "comment" | "action" | "attachment";
  text: string;
  owner: number | null;
  due: string;
  file: File | null;
}
const NO_ENTRY: Entry = { kind: "comment", text: "", owner: null, due: "", file: null };

export function CasePage() {
  const { caseId } = useParams();
  return <OneCase key={caseId} id={Number(caseId)} />;
}

function OneCase({ id }: { id: number }) {
  const client = useQueryClient();
  const detail = useQuery({
    queryKey: ["cases", id],
    queryFn: ({ signal }) => fetchCase(id, signal),
  });
  const people = useQuery({
    queryKey: ["cases", id, "people"],
    queryFn: ({ signal }) => fetchCasePeople(id, signal),
  });
  const [closing, setClosing] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const may = useCan();
  const me = useMe().data;
  const act = useCaseChange(id);
  // Kept here until saved, so that a comment, or another person's change, does not undo them.
  const [fields, setFields] = useState<Partial<CaseFields>>({});
  const [entry, setEntry] = useState(NO_ENTRY);

  const c = detail.data;
  if (!c) return unread([detail]);
  const open = c.status !== "Closed" && c.status !== "Cancelled";
  // A maintenance user works on the cases assigned to them, or that hold an action of theirs.
  const assigned = !!me && c.assignee_id === me.id;
  const manages = open && may("manage_cases", assigned);
  const works = open && may("work_on_cases", assigned);
  const observes = open && may("observe", assigned);
  const created = c.activities.find((a) => a.type === "created");
  const step = c.status === "Cancelled" ? -1 : FLOW.indexOf(c.status);
  const move = (to: Exclude<CaseStatus, "Open" | "Closed">) =>
    act.mutate(() => transitionCase(id, to));
  const changed = changesTo(c, fields);

  return (
    <>
      <UnsavedChanges
        dirty={Object.keys(changed).length > 0 || entry.text.trim() !== "" || entry.file !== null}
      />
      <PageHeader
        parent={{ label: "Cases", to: "/cases" }}
        title={`${c.number} ${c.title}`}
        sub={
          <span className="chips" style={{ alignItems: "center" }}>
            <Pill tone={caseStatusTone(c.status, c.outcome)}>{c.status}</Pill>
            <RecordLink to={`/assets/${c.asset_id}`}>{c.asset_code}</RecordLink>
            <span>
              Opened {formatDateTime(new Date(c.created_at))}
              {created?.author ? ` by ${created.author}` : ""}
              {c.alert_ids.length
                ? ` from alert ${c.alert_ids.map((a) => `A-${a}`).join(", ")}`
                : ""}
            </span>
          </span>
        }
        actions={
          manages ? (
            <>
              {c.status !== "Open" && (
                <button className="btn btn-g" type="button" onClick={() => setCancelling(true)}>
                  Cancel case
                </button>
              )}
              {c.status === "Investigating" && (
                <button
                  className="btn btn-s"
                  type="button"
                  disabled={act.isPending}
                  onClick={() => move("Action required")}
                >
                  Action required
                </button>
              )}
              {(c.status === "Investigating" || c.status === "Action required") && (
                <button
                  className="btn btn-s"
                  type="button"
                  disabled={act.isPending}
                  onClick={() => move("Monitoring")}
                >
                  Monitor
                </button>
              )}
              {c.status === "Monitoring" && (
                <button
                  className="btn btn-s"
                  type="button"
                  disabled={act.isPending}
                  onClick={() => move("Investigating")}
                >
                  Back to investigating
                </button>
              )}
              {c.status === "Monitoring" && (
                <button className="btn btn-p" type="button" onClick={() => setClosing(true)}>
                  Close case
                </button>
              )}
            </>
          ) : undefined
        }
      />
      <div
        className="steps"
        style={{ ["--n" as string]: "5" }}
        role="list"
        aria-label="Case status"
      >
        {FLOW.map((s, i) => (
          <div
            key={s}
            role="listitem"
            className={`stp${i === step ? " on" : i < step ? " done" : ""}`}
            aria-current={i === step ? "step" : undefined}
          >
            <span className="n">{i < step ? "✓" : i + 1}</span>
            {s}
          </div>
        ))}
      </div>
      <Fields
        c={c}
        people={people.data ?? []}
        editable={manages}
        draft={fields}
        onChange={(next) => setFields({ ...fields, ...next })}
        onSave={
          Object.keys(changed).length > 0 && !act.isPending
            ? () => act.mutate(() => updateCase(id, changed), { onSuccess: () => setFields({}) })
            : undefined
        }
      />
      <Problems messages={act.isError ? errorMessages(act.error) : []} />
      {c.status === "Cancelled" && <div className="notice warn">Cancelled: {c.cancel_reason}</div>}
      {c.status === "Closed" && (
        <div className="notice ok">
          Closed {c.closed_at ? formatDateTime(new Date(c.closed_at)) : ""} as{" "}
          {c.outcome ? OUTCOME_LABEL[c.outcome]?.toLowerCase() : "—"}
          {c.value_estimate ? `, value ${c.value_estimate.toLocaleString()}` : ""}.
          {c.lessons && <> Lessons: {c.lessons}</>}
        </div>
      )}
      <div className="half">
        <ActionsPanel c={c} open={works} caseOpen={open} />
        <Panel title={`Linked alert${c.snapshot.alerts.length === 1 ? "" : "s"}`}>
          {c.snapshot.alerts.map((a) => (
            <div key={a.id} className="li">
              <Badge>{a.priority ?? "—"}</Badge>
              <Link to={`/alerts?alert=${a.id}`}>A-{a.id}</Link>
              <span className="grow s13">
                {a.kind === "di" ? "Deviation Index" : `${shortTag(a.tag ?? "")} residual`},{" "}
                {a.severity.toLowerCase()}
              </span>
              <Pill tone={alertState(c.alert_states?.[a.id] ?? a.state).tone}>
                {alertState(c.alert_states?.[a.id] ?? a.state).label}
              </Pill>
            </div>
          ))}
        </Panel>
      </div>
      <Snapshot c={c} />
      <ActivityPanel
        c={c}
        open={observes}
        works={works}
        people={people.data ?? []}
        entry={entry}
        onEntry={setEntry}
      />
      {closing && (
        <CloseDialog
          c={c}
          onClose={() => setClosing(false)}
          onDone={(updated) => client.setQueryData(["cases", id], updated)}
        />
      )}
      {cancelling && (
        <CancelDialog
          c={c}
          onClose={() => setCancelling(false)}
          onDone={(updated) => client.setQueryData(["cases", id], updated)}
        />
      )}
    </>
  );
}

/** The fields that differ from what is stored. */
function changesTo(c: CaseDetail, draft: Partial<CaseFields>): Partial<CaseFields> {
  const keys = Object.keys(draft) as (keyof CaseFields)[];
  return Object.fromEntries(keys.filter((k) => draft[k] !== c[k]).map((k) => [k, draft[k]]));
}

function Fields({
  c,
  people,
  editable,
  draft,
  onChange,
  onSave,
}: {
  c: CaseDetail;
  people: { id: number; username: string; display_name: string }[];
  editable: boolean;
  draft: Partial<CaseFields>;
  onChange: (next: Partial<CaseFields>) => void;
  /** Undefined while there is nothing to save. */
  onSave: (() => void) | undefined;
}) {
  const shown: CaseFields = { ...c, ...draft };
  return (
    <section className="pnl" aria-label="Case fields">
      <div className="fline" style={{ marginBottom: 0 }}>
        <div className="fld">
          <label htmlFor="cs-p">Priority</label>
          <select
            id="cs-p"
            className="sl"
            value={shown.priority}
            disabled={!editable}
            onChange={(e) => onChange({ priority: e.target.value })}
          >
            {["P1", "P2", "P3", "P4"].map((p) => (
              <option key={p}>{p}</option>
            ))}
          </select>
        </div>
        <div className="fld">
          <label htmlFor="cs-a">Assignee</label>
          <select
            id="cs-a"
            className="sl"
            value={shown.assignee_id ?? ""}
            disabled={!editable}
            onChange={(e) =>
              onChange({ assignee_id: e.target.value ? Number(e.target.value) : null })
            }
          >
            <option value="">Unassigned</option>
            {people.map((p) => (
              <option key={p.id} value={p.id}>
                {p.display_name || p.username}
              </option>
            ))}
          </select>
        </div>
        <div className="fld">
          <label htmlFor="cs-d">Due</label>
          <input
            id="cs-d"
            className="in"
            type="date"
            value={shown.due ?? ""}
            disabled={!editable}
            onChange={(e) => onChange({ due: e.target.value || null })}
          />
        </div>
        <div className="fld">
          <label htmlFor="cs-w">Work order</label>
          <input
            id="cs-w"
            className="in mono"
            value={shown.work_order ?? ""}
            maxLength={40}
            disabled={!editable}
            placeholder="WO-"
            onChange={(e) => onChange({ work_order: e.target.value || null })}
          />
        </div>
        <span className="grow" />
        {c.overdue && (
          <span className="pill p-danger" style={{ marginBottom: 5 }}>
            <span className="d" />
            Overdue
          </span>
        )}
        {editable && (
          <button className="btn btn-s" type="button" disabled={!onSave} onClick={onSave}>
            Save
          </button>
        )}
      </div>
    </section>
  );
}

function ActivityPanel({
  c,
  open,
  works,
  people,
  entry,
  onEntry,
}: {
  c: CaseDetail;
  open: boolean;
  /** False for an operator, who adds comments only. */
  works: boolean;
  people: { id: number; username: string; display_name: string }[];
  entry: Entry;
  onEntry: (next: Entry) => void;
}) {
  const save = useCaseChange(c.id);
  const fileInput = useRef<HTMLInputElement>(null);
  const { kind, owner, due, file } = entry;
  const write = (next: Partial<Entry>) => onEntry({ ...entry, ...next });
  const add = () => {
    const text = entry.text.trim();
    if (save.isPending || (kind === "attachment" ? !file : !text)) return;
    save.mutate(
      () =>
        kind === "comment"
          ? addComment(c.id, text)
          : kind === "action"
            ? addAction(c.id, text, owner, due || null)
            : addAttachment(c.id, file!, text),
      {
        // Only now: an entry that was refused can be sent again.
        onSuccess: () => {
          onEntry({ ...NO_ENTRY, kind });
          if (fileInput.current) fileInput.current.value = "";
        },
      },
    );
  };
  const log = [...c.activities].reverse();
  return (
    <Panel title="Activity" id="lg-h">
      {open && (
        <>
          {works && (
            <div style={{ marginBottom: 12 }}>
              <Tabs
                label="Entry type"
                value={kind}
                onChange={(next) => write({ kind: next })}
                tabs={[
                  { value: "comment", label: "Comment" },
                  { value: "action", label: "Action" },
                  { value: "attachment", label: "Attachment" },
                ]}
              />
            </div>
          )}
          <div style={{ display: "flex", gap: 8, marginBottom: 12, flexWrap: "wrap" }}>
            {kind === "attachment" && (
              <input
                className="in"
                type="file"
                aria-label="File"
                ref={fileInput}
                style={{ paddingTop: 7 }}
                onChange={(e) => write({ file: e.target.files?.[0] ?? null })}
              />
            )}
            <input
              className="in"
              style={{ flex: 1, minWidth: 200 }}
              placeholder={
                kind === "comment"
                  ? "Add a comment"
                  : kind === "action"
                    ? "Describe the action"
                    : "What the file shows (optional)"
              }
              aria-label="New entry"
              value={entry.text}
              onChange={(e) => write({ text: e.target.value })}
              onKeyDown={(e) => e.key === "Enter" && add()}
            />
            {kind === "action" && (
              <>
                <select
                  className="sl"
                  aria-label="Owner"
                  style={{ width: 180 }}
                  value={owner ?? ""}
                  onChange={(e) => write({ owner: e.target.value ? Number(e.target.value) : null })}
                >
                  <option value="">Owner</option>
                  {people.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.display_name || p.username}
                    </option>
                  ))}
                </select>
                <input
                  className="in"
                  type="date"
                  aria-label="Due"
                  value={due}
                  onChange={(e) => write({ due: e.target.value })}
                />
              </>
            )}
            <button className="btn btn-s" type="button" disabled={save.isPending} onClick={add}>
              {save.isPending ? "Adding…" : "Add"}
            </button>
          </div>
          <Problems messages={save.isError ? errorMessages(save.error) : []} />
        </>
      )}
      <div className="tw">
        <table className="tb">
          <caption className="sr">Activity, newest first</caption>
          <thead>
            <tr>
              <th>Time</th>
              <th>Person</th>
              <th>Entry</th>
            </tr>
          </thead>
          <tbody>
            {log.map((e) => (
              <tr key={e.id}>
                <td className="sec">{formatDateTime(new Date(e.ts))}</td>
                <td>{e.author ?? "System"}</td>
                <td className="w">
                  {e.type === "attachment" && e.attachment_id ? (
                    <a href={attachmentUrl(c.id, e.attachment_id)}>{e.body || "Attachment"}</a>
                  ) : e.type === "state_change" ? (
                    statusChangeText(e.data, e.body)
                  ) : (
                    e.body
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}

function ActionsPanel({ c, caseOpen, open }: { c: CaseDetail; caseOpen: boolean; open: boolean }) {
  const act = useCaseChange(c.id);
  const may = useCan();
  const me = useMe().data;
  // The owner of an action may mark it done even when the case is someone else's.
  const owns = (a: CaseDetail["actions"][number]) =>
    caseOpen && a.owner_id !== null && a.owner_id === me?.id && may("work_on_cases", true);
  const done = c.actions.filter((a) => a.status === "done").length;
  const modes = c.snapshot.models.flatMap((m) =>
    (m.diagnosis ?? []).filter((d) => d.mode_id && named(d)).slice(0, 2),
  );
  return (
    <Panel
      title="Actions"
      id="ac-h"
      actions={
        <span className="meta">
          {done} of {c.actions.length} done
        </span>
      }
    >
      {c.actions.length === 0 && <p className="sec s13">No actions yet.</p>}
      {c.actions.map((a) => (
        <div key={a.id} className="li">
          <span className="grow s13">
            {a.description}{" "}
            <span className="meta">
              {a.owner ?? "No owner"}
              {a.status !== "done" && `, due ${day(a.due)}`}
            </span>
          </span>
          {a.status === "done" ? (
            <span className="pill p-success">
              <span className="d" />
              Done {a.done_at ? formatDateTime(new Date(a.done_at)).slice(0, 6) : ""}
            </span>
          ) : open || owns(a) ? (
            <button
              className="btn btn-s btn-sm"
              type="button"
              disabled={act.isPending}
              onClick={() => act.mutate(() => completeAction(c.id, a.id))}
            >
              Mark done
            </button>
          ) : null}
        </div>
      ))}
      {open && modes.length > 0 && (
        <div className="filters" style={{ marginTop: 8 }}>
          {modes.map((m) => (
            <button
              key={m.mode_id}
              className="btn btn-s btn-sm"
              type="button"
              disabled={act.isPending}
              onClick={() => act.mutate(() => addModeTasks(c.id, m.mode_id!))}
            >
              Add tasks of {m.name}
            </button>
          ))}
        </div>
      )}
      <Problems messages={act.isError ? errorMessages(act.error) : []} />
    </Panel>
  );
}

/** Whether a page may name the mode as a cause; older snapshots only say if it was evaluated. */
function named(d: NonNullable<CaseDetail["snapshot"]["models"][number]["diagnosis"]>[number]) {
  return d.supported ?? !d.insufficient_evidence;
}

/** From this share of the alert's cycles outside the training envelope, the case says so. */
const OUTSIDE_ENVELOPE_NOTICE = 0.5;

/** The evidence of each model whose alerts the case was opened from. */
function Snapshot({ c }: { c: CaseDetail }) {
  return c.snapshot.models.map((m, i) => <ModelSnapshot key={i} c={c} m={m} />);
}

function ModelSnapshot({ c, m }: { c: CaseDetail; m: CaseDetail["snapshot"]["models"][number] }) {
  const pts = (m.trend?.ts ?? []).map(
    (t, i) => [Date.parse(t), m.trend?.di[i] ?? null] as [number, number | null],
  );
  const health = m.trend?.health.filter((h) => h !== null).at(-1);
  const di = m.trend?.di.filter((h) => h !== null).at(-1);
  const top = [...(m.sensors ?? [])]
    .filter((s) => (s.contribution ?? 0) > 0)
    .sort((a, b) => (b.contribution ?? 0) - (a.contribution ?? 0))
    .slice(0, 3);
  const mode = m.diagnosis?.find(named);
  return (
    <Panel
      title="Evidence when the case was opened"
      actions={
        <span className="meta">{formatDateTime(new Date(c.snapshot.taken_at))}, frozen</span>
      }
    >
      {(m.outside_envelope ?? 0) >= OUTSIDE_ENVELOPE_NOTICE && (
        <p className="form-warning" role="status">
          {Math.round((m.outside_envelope ?? 0) * 100)} % of the cycles were outside the training
          range. Check the operating conditions first.
        </p>
      )}
      {pts.length ? (
        <Chart
          from={pts[0]![0]}
          to={pts.at(-1)![0]}
          height={200}
          yMin={0}
          label="Deviation trend at case creation"
          yTitle="Deviation, %"
          unit="%"
          toolbar
          zones={m.limits ? diZones(m.limits.warning, m.limits.alert) : undefined}
          series={[{ points: pts, cls: "pv", name: "Deviation Index", unit: "%" }]}
          limits={
            m.limits
              ? [
                  { value: m.limits.warning, cls: "lw" },
                  { value: m.limits.alert, cls: "la" },
                ]
              : []
          }
        />
      ) : (
        <Empty>No trend was stored.</Empty>
      )}
      <dl className="kvs k2" style={{ marginTop: 8 }}>
        <dt>Health</dt>
        <dd>
          {health === undefined || health === null ? "n/a" : Math.round(health)}
          {di !== undefined && di !== null ? `, deviation ${di.toFixed(1)} %` : ""}
        </dd>
        <dt>Contributors</dt>
        <dd>
          {top.length
            ? top
                .map(
                  (s) =>
                    `${shortTag(s.source_name ?? "")} ${Math.round((s.contribution ?? 0) * 100)} %`,
                )
                .join(", ")
            : "—"}
        </dd>
        <dt>Top mode</dt>
        <dd>{mode ? `${mode.name}, ${Math.round(mode.score ?? 0)} %` : "No clear match"}</dd>
        {m.forecast && (
          <>
            <dt>Forecast</dt>
            <dd>
              {m.forecast.valid
                ? `${m.forecast.urgency}, ${Math.round(m.forecast.lower_h ?? 0)} to ${m.forecast.upper_h === null ? "more" : Math.round(m.forecast.upper_h)} h`
                : "No trend to the limit"}
            </dd>
          </>
        )}
      </dl>
    </Panel>
  );
}

const BASIS = [
  "Avoided unplanned downtime",
  "Avoided secondary damage",
  "Planned instead of emergency repair",
  "None claimed",
];

function CloseDialog({
  c,
  onClose,
  onDone,
}: {
  c: CaseDetail;
  onClose: () => void;
  onDone: (c: CaseDetail) => void;
}) {
  const client = useQueryClient();
  const asset = useQuery({
    queryKey: ["assets", c.asset_id],
    queryFn: ({ signal }) => fetchAsset(c.asset_id, signal),
  });
  const modes = useQuery({
    queryKey: ["library", asset.data?.asset_type ?? null],
    queryFn: ({ signal }) => fetchLibrary(asset.data?.asset_type ?? null, false, signal),
    enabled: asset.isSuccess,
  });
  const [outcome, setOutcome] = useState<Outcome | "">("");
  const [mode, setMode] = useState("");
  const [value, setValue] = useState("");
  const [basis, setBasis] = useState(BASIS[0]!);
  const [lessons, setLessons] = useState("");
  const [dcsAlarm, setDcsAlarm] = useState("");
  const [failure, setFailure] = useState("");
  const sensors = [
    ...new Map(
      c.snapshot.models
        .flatMap((m) => m.sensors ?? [])
        .map((s) => [s.tag_id, s.source_name ?? `Tag ${s.tag_id}`] as const),
    ),
  ];
  const [sensor, setSensor] = useState("");
  const [tried, setTried] = useState(false);
  const finding = outcome === "true_finding";
  const amount = readNumber(value);
  const unclear = value.trim() !== "" && (amount === null || amount < 0);
  const close = useMutation({
    mutationFn: () =>
      closeCase(c.id, {
        outcome: outcome as Outcome,
        confirmed_mode_id: finding ? Number(mode) : null,
        sensor_ids: outcome === "sensor_issue" && sensor ? [Number(sensor)] : [],
        dcs_alarm_at: finding && dcsAlarm ? fromZoneInput(dcsAlarm).toISOString() : null,
        functional_failure_at: finding && failure ? fromZoneInput(failure).toISOString() : null,
        value_estimate: amount,
        lessons:
          [lessons.trim(), value.trim() && basis !== "None claimed" ? `Value basis: ${basis}.` : ""]
            .filter(Boolean)
            .join(" ") || null,
      }),
    onSuccess: (updated) => {
      onDone(updated);
      void client.invalidateQueries({ queryKey: ["cases"] });
      void client.invalidateQueries({ queryKey: ["alerts"] });
      onClose();
    },
  });
  const valid = outcome !== "" && (outcome !== "true_finding" || mode !== "") && !unclear;
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title={`Close case ${c.number}`}
      footer={
        <>
          <button className="btn btn-s" type="button" onClick={onClose}>
            Cancel
          </button>
          <button
            className="btn btn-p"
            type="button"
            disabled={close.isPending}
            onClick={() => {
              setTried(true);
              if (valid) close.mutate();
            }}
          >
            Close case
          </button>
        </>
      }
    >
      <div className="fld">
        <label htmlFor="cl-o">Outcome (required)</label>
        <select
          id="cl-o"
          className="sl"
          value={outcome}
          onChange={(e) => setOutcome(e.target.value as Outcome | "")}
        >
          <option value="">Select an outcome</option>
          {Object.entries(OUTCOME_LABEL).map(([v, l]) => (
            <option key={v} value={v}>
              {l}
            </option>
          ))}
        </select>
        {tried && !outcome && <span className="err">Select an outcome.</span>}
      </div>
      <div className="fld">
        <label htmlFor="cl-m">
          Confirmed failure mode{outcome === "true_finding" ? " (required)" : ""}
        </label>
        <select
          id="cl-m"
          className="sl"
          value={mode}
          disabled={outcome !== "true_finding"}
          onChange={(e) => setMode(e.target.value)}
        >
          <option value="">Select a failure mode</option>
          {(modes.data ?? []).map((m) => (
            <option key={m.id} value={m.id}>
              {m.name}
            </option>
          ))}
        </select>
        {tried && outcome === "true_finding" && !mode && (
          <span className="err">A true finding needs the confirmed failure mode.</span>
        )}
      </div>
      <div className="fg">
        <div className="fld">
          <label htmlFor="cl-v">Estimated value of the finding</label>
          <input
            id="cl-v"
            className="in"
            inputMode="decimal"
            placeholder="For example 42000"
            value={value}
            onChange={(e) => setValue(e.target.value)}
          />
          {unclear ? (
            <span className="err">
              {amount === null ? NUMBER_HINT : "The value cannot be below 0."}
            </span>
          ) : (
            amount !== null && <span className="meta">Stored as {amount.toLocaleString()}</span>
          )}
        </div>
        <div className="fld">
          <label htmlFor="cl-b">Basis of the estimate</label>
          <select id="cl-b" className="sl" value={basis} onChange={(e) => setBasis(e.target.value)}>
            {BASIS.map((b) => (
              <option key={b}>{b}</option>
            ))}
          </select>
        </div>
      </div>
      <div className="fld">
        <label htmlFor="cl-l">Lessons learned</label>
        <textarea
          id="cl-l"
          className="ta"
          placeholder="What did the data show, and how early?"
          value={lessons}
          onChange={(e) => setLessons(e.target.value)}
        />
      </div>
      {finding && <p className="meta">Times are in {timeZoneLabel()}.</p>}
      {finding && (
        <div className="fg">
          <div className="fld">
            <label htmlFor="cl-dcs">DCS alarm came at (if it did)</label>
            <input
              id="cl-dcs"
              className="in"
              type="datetime-local"
              value={dcsAlarm}
              onChange={(e) => setDcsAlarm(e.target.value)}
            />
          </div>
          <div className="fld">
            <label htmlFor="cl-ff">Functional failure at (if it failed)</label>
            <input
              id="cl-ff"
              className="in"
              type="datetime-local"
              value={failure}
              onChange={(e) => setFailure(e.target.value)}
            />
          </div>
          <p className="meta span2">Leave blank what did not happen.</p>
        </div>
      )}
      {outcome === "sensor_issue" && (
        <div className="fld">
          <label htmlFor="cl-s">Sensor with the issue</label>
          <select
            id="cl-s"
            className="sl mono"
            value={sensor}
            onChange={(e) => setSensor(e.target.value)}
          >
            <option value="">The sensors of the case's sensor alerts</option>
            {sensors.map(([id, name]) => (
              <option key={id} value={id}>
                {name}
              </option>
            ))}
          </select>
        </div>
      )}
      {outcome === "false_alert" && (
        <div className="notice">
          The model engineers will be asked to review the alert limits of {c.asset_code}.
        </div>
      )}
      {outcome === "known_condition" && (
        <div className="notice">
          The model engineers will be asked to train on this condition or filter it out.
        </div>
      )}
      {outcome === "sensor_issue" && (
        <div className="notice">
          The model engineers will be asked to tune the data-quality rules. Raise a work order if
          the sensor needs repair.
        </div>
      )}
      <Problems messages={close.isError ? errorMessages(close.error) : []} />
    </Dialog>
  );
}

function CancelDialog({
  c,
  onClose,
  onDone,
}: {
  c: CaseDetail;
  onClose: () => void;
  onDone: (c: CaseDetail) => void;
}) {
  const client = useQueryClient();
  const [reason, setReason] = useState("");
  const cancel = useMutation({
    mutationFn: () => transitionCase(c.id, "Cancelled", reason.trim()),
    onSuccess: (updated) => {
      onDone(updated);
      void client.invalidateQueries({ queryKey: ["cases"] });
      onClose();
    },
  });
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title={`Cancel case ${c.number}`}
      footer={
        <>
          <button className="btn btn-s" type="button" onClick={onClose}>
            Keep the case
          </button>
          <button
            className="btn btn-d"
            type="button"
            disabled={!reason.trim() || cancel.isPending}
            onClick={() => cancel.mutate()}
          >
            Cancel case
          </button>
        </>
      }
    >
      <p className="sec s13">For duplicates and mistakes. The record is kept.</p>
      <div className="fld">
        <label htmlFor="cn-r">Reason (required)</label>
        <textarea
          id="cn-r"
          className="ta"
          value={reason}
          onChange={(e) => setReason(e.target.value)}
        />
      </div>
      <Problems messages={cancel.isError ? errorMessages(cancel.error) : []} />
    </Dialog>
  );
}
