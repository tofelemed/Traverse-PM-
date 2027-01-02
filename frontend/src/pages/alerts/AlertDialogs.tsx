import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router-dom";

import { acknowledgeAlerts, fetchAlertSettings, judgeAlerts, shelveAlerts } from "../../api/alerts";
import { createCase, fetchAssetPeople } from "../../api/cases";
import { errorMessages } from "../../api/client";
import { fetchDiagnosis } from "../../api/diagnostics";
import type { Alert, Judgement } from "../../api/types";
import { formatDateTime, toZoneInput } from "../../app/format";
import { JUDGEMENT_LABEL, causeName } from "../../app/words";
import { Dialog, Pill, Problems } from "../../components/ui";
import { modelText, proposedDue, shelveChoices } from "./alertsModel";

function useRefresh() {
  const client = useQueryClient();
  return () =>
    Promise.all(
      ["alerts", "fleet", "assets", "cases", "models", "reports"].map((k) =>
        client.invalidateQueries({ queryKey: [k] }),
      ),
    );
}

function Selected({ alerts }: { alerts: readonly Alert[] }) {
  return (
    <div>
      {alerts.map((a) => (
        <div key={a.id} className="li">
          <Pill>{a.priority ?? "—"}</Pill>
          <span className="mono">A-{a.id}</span>
          <span className="grow s13">{modelText(a)}</span>
        </div>
      ))}
    </div>
  );
}

function JudgementSelect({
  value,
  none,
  onChange,
}: {
  value: Judgement | "";
  /** The choice that says nothing yet. */
  none: string;
  onChange: (value: Judgement | "") => void;
}) {
  return (
    <div className="fld">
      <label htmlFor="ju-w">What was it?</label>
      <select
        id="ju-w"
        className="sl"
        value={value}
        onChange={(e) => onChange(e.target.value as Judgement | "")}
      >
        <option value="">{none}</option>
        {Object.entries(JUDGEMENT_LABEL).map(([v, label]) => (
          <option key={v} value={v}>
            {label}
          </option>
        ))}
      </select>
    </div>
  );
}

/** What alerts that ended without a case turned out to be; a later judgement replaces it. */
export function JudgeDialog({
  alerts,
  onClose,
}: {
  alerts: readonly Alert[];
  onClose: (done: boolean) => void;
}) {
  const before = alerts.length === 1 ? alerts[0]!.judgement : null;
  const [what, setWhat] = useState<Judgement | "">(before ?? "");
  const [comment, setComment] = useState("");
  const [tried, setTried] = useState(false);
  const refresh = useRefresh();
  const judge = useMutation({
    mutationFn: (judgement: Judgement) =>
      judgeAlerts(
        alerts.map((a) => a.id),
        judgement,
        comment.trim() || null,
      ),
    onSuccess: async () => {
      await refresh();
      onClose(true);
    },
  });
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose(false)}
      title={
        before
          ? "Change judgement"
          : `Judge ${alerts.length} alert${alerts.length === 1 ? "" : "s"}`
      }
      footer={
        <>
          <button className="btn btn-s" type="button" onClick={() => onClose(false)}>
            Cancel
          </button>
          <button
            className="btn btn-p"
            type="button"
            disabled={judge.isPending}
            onClick={() => {
              setTried(true);
              if (what) judge.mutate(what);
            }}
          >
            Save
          </button>
        </>
      }
    >
      <Selected alerts={alerts} />
      <JudgementSelect value={what} none="Select one" onChange={setWhat} />
      {tried && !what && <span className="err">Select what it was.</span>}
      <div className="fld">
        <label htmlFor="ju-c">Comment (optional, kept in the history)</label>
        <textarea
          id="ju-c"
          className="ta"
          value={comment}
          onChange={(e) => setComment(e.target.value)}
        />
      </div>
      <Problems messages={judge.isError ? errorMessages(judge.error) : []} />
    </Dialog>
  );
}

export function AckDialog({
  alerts,
  onClose,
}: {
  alerts: readonly Alert[];
  onClose: (done: boolean) => void;
}) {
  const [comment, setComment] = useState("");
  const [what, setWhat] = useState<Judgement | "">("");
  // Acknowledging these closes them. The outcome of its case judges an alert that has one.
  const ended = alerts.filter((a) => !a.condition_active);
  const judged = ended.some((a) => !a.case_id);
  const refresh = useRefresh();
  const ack = useMutation({
    mutationFn: () =>
      acknowledgeAlerts(
        alerts.map((a) => a.id),
        comment.trim() || null,
        judged && what ? what : null,
      ),
    onSuccess: async () => {
      await refresh();
      onClose(true);
    },
  });
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose(false)}
      title={`Acknowledge ${alerts.length} alert${alerts.length === 1 ? "" : "s"}`}
      footer={
        <>
          <button className="btn btn-s" type="button" onClick={() => onClose(false)}>
            Cancel
          </button>
          <button
            className="btn btn-p"
            type="button"
            disabled={ack.isPending}
            onClick={() => ack.mutate()}
          >
            Acknowledge
          </button>
        </>
      }
    >
      <Selected alerts={alerts} />
      <div className="fld">
        <label htmlFor="ack-c">Comment (optional, kept in the history)</label>
        <textarea
          id="ack-c"
          className="ta"
          placeholder="What you checked or plan to do"
          value={comment}
          onChange={(e) => setComment(e.target.value)}
        />
      </div>
      {judged && <JudgementSelect value={what} none="Judge later" onChange={setWhat} />}
      <p className="sec s13">
        {ended.length === 0
          ? "The alert stays open until the condition clears."
          : ended.length === alerts.length
            ? "The condition has cleared, so this closes the alert."
            : `${ended.length} of them ended and will close.`}
      </p>
      <Problems messages={ack.isError ? errorMessages(ack.error) : []} />
    </Dialog>
  );
}

export function ShelveDialog({
  alerts,
  onClose,
}: {
  alerts: readonly Alert[];
  onClose: (done: boolean) => void;
}) {
  const settings = useQuery({
    queryKey: ["alerts", "settings"],
    queryFn: ({ signal }) => fetchAlertSettings(signal),
  });
  const choices = shelveChoices(settings.data?.max_shelve_days ?? 7);
  const [reason, setReason] = useState("");
  const [minutes, setMinutes] = useState(8 * 60);
  const [retrain, setRetrain] = useState(false);
  const [tried, setTried] = useState(false);
  const refresh = useRefresh();
  const shelve = useMutation({
    mutationFn: () =>
      shelveAlerts(
        alerts.map((a) => a.id),
        reason.trim(),
        minutes,
        retrain,
      ),
    onSuccess: async () => {
      await refresh();
      onClose(true);
    },
  });
  const [now] = useState(() => Date.now());
  const ends = new Date(now + minutes * 60_000);
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose(false)}
      title={`Shelve ${alerts.length} alert${alerts.length === 1 ? "" : "s"}`}
      footer={
        <>
          <button className="btn btn-s" type="button" onClick={() => onClose(false)}>
            Cancel
          </button>
          <button
            className="btn btn-p"
            type="button"
            disabled={shelve.isPending}
            onClick={() => {
              setTried(true);
              if (reason.trim()) shelve.mutate();
            }}
          >
            Shelve
          </button>
        </>
      }
    >
      <p className="sec s13">Shelved alerts are silent until the shelf ends.</p>
      {alerts.length > 1 && <Selected alerts={alerts} />}
      <div className="fld">
        <label htmlFor="sh-r">Reason (required)</label>
        <textarea
          id="sh-r"
          className="ta"
          value={reason}
          onChange={(e) => setReason(e.target.value)}
          placeholder="For example blade cleaning scheduled, work order 44812"
        />
        {tried && !reason.trim() && <span className="err">Enter a reason to shelve.</span>}
      </div>
      <div className="fg">
        <div className="fld">
          <label htmlFor="sh-d">For</label>
          <select
            id="sh-d"
            className="sl"
            value={minutes}
            onChange={(e) => setMinutes(Number(e.target.value))}
          >
            {choices
              .filter(([m]) => m <= (settings.data?.max_shelve_days ?? 7) * 1440)
              .map(([m, label]) => (
                <option key={m} value={m}>
                  {label}
                </option>
              ))}
          </select>
        </div>
        <div className="fld">
          <label htmlFor="sh-e">Ends</label>
          <input id="sh-e" className="in" value={formatDateTime(ends)} disabled />
        </div>
      </div>
      <label className="chk">
        <input type="checkbox" checked={retrain} onChange={(e) => setRetrain(e.target.checked)} />
        <span>The model was not trained on this condition: ask for a retrain</span>
      </label>
      <Problems messages={shelve.isError ? errorMessages(shelve.error) : []} />
    </Dialog>
  );
}

/** Create a case from alerts of one equipment: title, priority, assignee, due date and the
 * recommended tasks of the best-matching failure mode. */
export function CaseDialog({
  alerts,
  assetId,
  assetLabel,
  onClose,
}: {
  alerts: readonly Alert[];
  assetId: number;
  assetLabel: string;
  onClose: (done: boolean) => void;
}) {
  const navigate = useNavigate();
  const refresh = useRefresh();
  const first = alerts[0];
  const prio = [...alerts].map((a) => a.priority ?? "P4").sort()[0] ?? "P4";
  const diag = useQuery({
    queryKey: ["models", first?.model_id, "diagnosis", "now"],
    queryFn: ({ signal }) => fetchDiagnosis(first!.model_id, null, signal),
    enabled: !!first,
  });
  const cause = diag.data?.cause;
  const people = useQuery({
    queryKey: ["people", assetId],
    queryFn: ({ signal }) => fetchAssetPeople(assetId, signal),
  });
  const [ownTitle, setTitle] = useState<string | null>(null); // the cause names it until then
  const [priority, setPriority] = useState(prio);
  const [assignee, setAssignee] = useState<number | null>(null);
  // Until the person decides: only the tasks of a cause that its symptoms confirm.
  const [picked, setTasks] = useState<boolean | null>(null);
  const tasks = picked ?? !!cause?.confirmed;
  const repair = diag.data?.modes.find((m) => m.mode.id === cause?.mode_id)?.mode;
  const [opened] = useState(() => Date.now());
  const [ownDue, setDue] = useState<string | null>(null); // follows the case until it is set
  const offered = proposedDue(alerts, priority, opened, tasks ? (repair?.lead_days ?? 0) : 0);
  const due = ownDue ?? toZoneInput(offered).slice(0, 10);
  const title =
    ownTitle ??
    (cause ? `${assetLabel.split(" ")[0]} ${causeName(cause).toLowerCase()} suspected` : "");
  const create = useMutation({
    mutationFn: () =>
      createCase({
        alert_ids: alerts.map((a) => a.id),
        title: title.trim() || null,
        priority,
        assignee_id: assignee,
        due: due || null,
        mode_id: tasks && cause ? cause.mode_id : null,
      }),
    onSuccess: async (made) => {
      await refresh();
      onClose(true);
      void navigate(`/cases/${made.id}`);
    },
  });
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose(false)}
      title="Create case"
      footer={
        <>
          <button className="btn btn-s" type="button" onClick={() => onClose(false)}>
            Cancel
          </button>
          <button
            className="btn btn-p"
            type="button"
            disabled={create.isPending}
            onClick={() => create.mutate()}
          >
            Create case
          </button>
        </>
      }
    >
      <div className="fld">
        <label htmlFor="ca-t">Title</label>
        <input
          id="ca-t"
          className="in"
          value={title}
          placeholder={`${assetLabel}: describe the problem`}
          onChange={(e) => setTitle(e.target.value)}
        />
      </div>
      <div className="fg">
        <div className="fld">
          <label htmlFor="ca-e">Equipment</label>
          <input id="ca-e" className="in" value={assetLabel} disabled />
        </div>
        <div className="fld">
          <label htmlFor="ca-p">Priority</label>
          <select
            id="ca-p"
            className="sl"
            value={priority}
            onChange={(e) => setPriority(e.target.value)}
          >
            {["P1", "P2", "P3", "P4"].map((p) => (
              <option key={p} value={p}>
                {p === prio ? `${p}, from the alert` : p}
              </option>
            ))}
          </select>
        </div>
        <div className="fld">
          <label htmlFor="ca-a">Assign to</label>
          <select
            id="ca-a"
            className="sl"
            value={assignee ?? ""}
            onChange={(e) => setAssignee(e.target.value ? Number(e.target.value) : null)}
          >
            <option value="">Unassigned</option>
            {(people.data ?? []).map((p) => (
              <option key={p.id} value={p.id}>
                {p.display_name || p.username}
              </option>
            ))}
          </select>
        </div>
        <div className="fld">
          <label htmlFor="ca-d">Due</label>
          <input
            id="ca-d"
            className="in"
            type="date"
            min={toZoneInput(new Date()).slice(0, 10)}
            value={due}
            onChange={(e) => setDue(e.target.value)}
          />
          {due && due < toZoneInput(new Date()).slice(0, 10) && (
            <span className="form-warning">This date has passed.</span>
          )}
        </div>
      </div>
      {cause && (
        <label className="chk">
          <input type="checkbox" checked={tasks} onChange={(e) => setTasks(e.target.checked)} />
          Add the recommended tasks of {cause.name.toLowerCase()}
          {!cause.confirmed && ", not confirmed"}
        </label>
      )}
      <div className="notice">
        The evidence is attached as it stands now. Alerts:{" "}
        {alerts.map((a) => `A-${a.id}`).join(", ")}.
      </div>
      <Problems messages={create.isError ? errorMessages(create.error) : []} />
    </Dialog>
  );
}
