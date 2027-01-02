import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";

import { fetchPlantCurrency } from "../../api/admin";
import {
  type CaseAction,
  type CaseDetail,
  type CaseStatus,
  addAction,
  addAttachment,
  addComment,
  addModeTasks,
  attachmentUrl,
  completeAction,
  fetchCase,
  fetchCasePeople,
  reopenAction,
  transitionCase,
  updateCase,
} from "../../api/cases";
import { errorMessages } from "../../api/client";
import { fetchLibrary } from "../../api/diagnostics";
import { dayText, formatDateTime, formatRecorded, toZoneInput } from "../../app/format";
import { timeLeft } from "../../app/actBy";
import { useCan } from "../../app/permissions";
import { useMe } from "../../app/session";
import { taskText } from "../../app/work";
import { caseStatusTone, OUTCOME_LABEL, alertState, lowerFirst, shortTag } from "../../app/words";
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
import { ActBy } from "../../components/ActBy";
import { NumberInput } from "../../components/NumberInput";
import { SimilarCases } from "../../components/SimilarCases";
import { unread } from "../../components/unread";
import { UnsavedChanges } from "../../components/UnsavedChanges";
import { urgencyText } from "../diagnostics/forecastModel";
import { CloseDialog } from "./CloseCase";
import { PlanDialog } from "./PlanDialog";
import { WorkEffectPanels } from "./WorkEffect";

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

type CaseFields = Pick<CaseDetail, "priority" | "assignee_id" | "due" | "work_order" | "lead_days">;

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
  // What those fields held when the change was begun: another person may save one meanwhile.
  const [seen, setSeen] = useState<Partial<CaseFields>>({});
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
  const passed = new Set<unknown>([
    "Open",
    ...c.activities.filter((a) => a.type === "state_change").map((a) => a.data.to),
  ]);
  const move = (to: Exclude<CaseStatus, "Open" | "Closed">) =>
    act.mutate(() => transitionCase(id, to));
  const changed = changesTo(c, fields);
  const edit = (next: Partial<CaseFields>) => {
    setFields({ ...fields, ...next });
    const begun = (Object.keys(next) as (keyof CaseFields)[]).map((k) => [k, c[k]]);
    setSeen({ ...(Object.fromEntries(begun) as Partial<CaseFields>), ...seen });
  };
  const saveFields = () =>
    act.mutate(() => updateCase(id, { ...changed, seen: pick(seen, Object.keys(changed)) }), {
      onSuccess: () => setFields({}),
      onError: () => void client.invalidateQueries({ queryKey: ["cases", id] }),
      onSettled: () => setSeen({}),
    });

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
              Opened {formatRecorded(new Date(c.created_at))}
              {created?.author ? ` by ${created.author}` : ""}
              {c.alert_ids.length
                ? ` from alert ${c.alert_ids.map((a) => `A-${a}`).join(", ")}`
                : ""}
              {c.functional_failure_at
                ? `, failed ${formatRecorded(new Date(c.functional_failure_at))}`
                : ""}
            </span>
          </span>
        }
        actions={
          manages ? (
            <>
              {(c.status === "Open" || c.status === "Investigating") && (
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
                  onClick={() => move("Action required")}
                >
                  Action required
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
            className={`stp${i === step ? " on" : passed.has(s) ? " done" : ""}`}
            aria-current={i === step ? "step" : undefined}
          >
            <span className="n">{i !== step && passed.has(s) ? "✓" : i + 1}</span>
            {s}
          </div>
        ))}
      </div>
      <Fields
        c={c}
        people={people.data ?? []}
        editable={manages}
        draft={fields}
        onChange={edit}
        onSave={Object.keys(changed).length > 0 && !act.isPending ? saveFields : undefined}
      />
      <Problems messages={act.isError ? errorMessages(act.error) : []} />
      {c.status === "Cancelled" && <div className="notice warn">Cancelled: {c.cancel_reason}</div>}
      {c.status === "Closed" && <Closed c={c} />}
      <div className="half">
        <ActionsPanel c={c} open={works} caseOpen={open} />
        <Panel title={`Linked alert${c.snapshot.alerts.length === 1 ? "" : "s"}`}>
          {c.snapshot.alerts.length === 0 && (
            <p className="sec s13">No alert announced this failure.</p>
          )}
          {c.snapshot.alerts.map((a) => (
            <div key={a.id} className="li">
              <Badge>{a.priority ?? "—"}</Badge>
              <Link to={`/alerts?alert=${a.id}`}>A-{a.id}</Link>
              <span className="grow s13">
                {a.kind === "di"
                  ? "Deviation Index"
                  : `${shortTag(a.tag ?? "")}${a.limit ? `: ${lowerFirst(a.limit)}` : " residual"}`}
                , {a.severity.toLowerCase()}
              </span>
              <Pill tone={alertState(c.alert_states?.[a.id] ?? a.state).tone}>
                {alertState(c.alert_states?.[a.id] ?? a.state).label}
              </Pill>
            </div>
          ))}
        </Panel>
      </div>
      <SimilarCases of={{ case_id: c.id }} />
      <WorkEffectPanels c={c} />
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

/** What came of a closed case. */
function Closed({ c }: { c: CaseDetail }) {
  const currency = useQuery({
    queryKey: ["plant", "currency"],
    queryFn: ({ signal }) => fetchPlantCurrency(signal),
    enabled: !!c.value_estimate,
  });
  const value = [currency.data, c.value_estimate?.toLocaleString("en-GB")]
    .filter(Boolean)
    .join(" ");
  const facts = [
    `Closed ${c.closed_at ? formatRecorded(new Date(c.closed_at)) : ""} as ${
      c.outcome ? OUTCOME_LABEL[c.outcome]!.toLowerCase() : "—"
    }${c.mode_other ? `: ${c.mode_other}` : ""}`,
    c.avoided && "The work avoided a failure",
    c.value_estimate && `Value ${value}${c.value_basis ? `: ${c.value_basis.toLowerCase()}` : ""}`,
    c.lessons && `Lessons: ${c.lessons.replace(/\.$/, "")}`,
  ];
  return <div className="notice ok">{facts.filter(Boolean).join(". ")}.</div>;
}

const pick = <T extends object>(from: T, keys: readonly string[]): Partial<T> =>
  Object.fromEntries(Object.entries(from).filter(([k]) => keys.includes(k))) as Partial<T>;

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
        <div className="fld" style={{ width: 88 }}>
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
        <div className="fld" style={{ width: 152 }}>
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
        <div className="fld" style={{ width: 144 }}>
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
        <div className="fld" style={{ width: 152 }}>
          <label htmlFor="cs-l">Days for parts and crew</label>
          <NumberInput
            id="cs-l"
            value={shown.lead_days ?? null}
            disabled={!editable}
            onChange={(lead_days) => onChange({ lead_days })}
          />
        </div>
        <span className="grow" />
        <span style={{ marginBottom: 5 }}>
          <ActBy of={c} due={c.due} sentence />
        </span>
        {c.overdue && (
          <span className="pill p-danger" style={{ marginBottom: 5 }}>
            <span className="d" />
            Overdue
          </span>
        )}
        {editable && (
          <button
            className="btn btn-s"
            type="button"
            disabled={!onSave || Number.isNaN(shown.lead_days)}
            onClick={onSave}
          >
            Save
          </button>
        )}
      </div>
      {editable && c.status === "Open" && (
        <p className="sec s13" style={{ marginTop: 8 }}>
          Assign the case to start the investigation.
        </p>
      )}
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
                  style={{ width: 150 }}
                  min={toZoneInput(new Date()).slice(0, 10)}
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
  const [planning, setPlanning] = useState<CaseAction | null>(null);
  // The owner of an action may mark it done even when the case is someone else's.
  const owns = (a: CaseAction) =>
    caseOpen && a.owner_id !== null && a.owner_id === me?.id && may("work_on_cases", true);
  const done = c.actions.filter((a) => a.status === "done").length;
  const likely = c.snapshot.models.flatMap((m) =>
    (m.diagnosis ?? []).filter((d) => d.mode_id && named(d)).slice(0, 2),
  );
  const library = useQuery({
    queryKey: ["library", null],
    queryFn: ({ signal }) => fetchLibrary(null, false, signal),
    enabled: open && likely.length > 0,
  });
  // The case takes each task once: a mode with none left is not offered.
  const known = new Set(c.actions.map((a) => a.description));
  const modes = likely.filter(
    (d) =>
      library.isError ||
      library.data?.find((m) => m.id === d.mode_id)?.tasks.some((t) => !known.has(t.description)),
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
            <span className="meta whole">
              {a.owner ?? "No owner"}
              {a.status !== "done" && (a.due ? `, due ${dayText(a.due)}` : ", no due date")}
              {taskText(a) && `. ${taskText(a)}`}
            </span>
          </span>
          {a.status === "done" ? (
            <span className="pill p-success">
              <span className="d" />
              Done {a.done_at ? formatDateTime(new Date(a.done_at)).slice(0, 6) : ""}
            </span>
          ) : null}
          {!(open || owns(a)) ? null : a.status === "done" ? (
            <button
              className="btn btn-g btn-sm"
              type="button"
              aria-label={`Reopen: ${a.description}`}
              disabled={act.isPending}
              onClick={() => act.mutate(() => reopenAction(c.id, a.id))}
            >
              Reopen
            </button>
          ) : (
            <>
              {open && (
                <button
                  className="btn btn-s btn-sm"
                  type="button"
                  aria-label={`Plan: ${a.description}`}
                  onClick={() => setPlanning(a)}
                >
                  Plan
                </button>
              )}
              <button
                className="btn btn-s btn-sm"
                type="button"
                disabled={act.isPending}
                onClick={() => act.mutate(() => completeAction(c.id, a.id))}
              >
                Mark done
              </button>
            </>
          )}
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
      {planning && (
        <PlanDialog
          caseId={c.id}
          action={planning}
          due={planning.due}
          onClose={() => setPlanning(null)}
        />
      )}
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
  const left = m.forecast && timeLeft(m.forecast, Date.parse(c.snapshot.taken_at));
  return (
    <Panel
      title="Evidence when the case was opened"
      actions={
        <span className="meta">{formatDateTime(new Date(c.snapshot.taken_at))}, frozen</span>
      }
    >
      {(m.outside_envelope ?? 0) >= OUTSIDE_ENVELOPE_NOTICE && (
        <p className="notice warn" role="status" style={{ marginBottom: 8 }}>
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
                ? m.forecast.upper_h === 0
                  ? "Limit already passed"
                  : urgencyText(m.forecast.urgency, left!.lower, left!.upper, left!.median)
                : "No trend to the limit"}
            </dd>
          </>
        )}
      </dl>
    </Panel>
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
