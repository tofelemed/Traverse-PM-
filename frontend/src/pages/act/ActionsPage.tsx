import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import {
  type PlannedAction,
  completeAction,
  fetchActions,
  fetchCasePeople,
  planAction,
} from "../../api/cases";
import { errorMessages } from "../../api/client";
import { useCan } from "../../app/permissions";
import { useScope } from "../../app/scope";
import { useMe } from "../../app/session";
import {
  Dialog,
  Empty,
  HowTo,
  ICONS,
  IdChip,
  Kpis,
  PageHeader,
  Panel,
  Pill,
  Problems,
} from "../../components/ui";
import { formatDay } from "../../app/format";
import { type Planning, dayText, inView, limitText, planOf } from "./actionsModel";

/** Every open action across the cases, the earliest due first: the planner's work list. */
export function ActionsPage() {
  const scope = useScope();
  const me = useMe().data;
  const may = useCan();
  const client = useQueryClient();
  const [params, setParams] = useSearchParams();
  const view = (params.get("view") as Planning | null) ?? "all";
  const mine = params.get("mine") === "1";
  const done = params.get("status") === "done";
  const unit = params.get("unit") ?? "";
  const [editing, setEditing] = useState<PlannedAction | null>(null);
  const [today] = useState(() => Date.now());
  const set = (key: string, value: string) =>
    setParams(
      (now) => {
        if (value) now.set(key, value);
        else now.delete(key);
        return now;
      },
      { replace: true },
    );
  const actions = useQuery({
    queryKey: ["cases", "actions", done, mine],
    queryFn: ({ signal }) => fetchActions(done ? "done" : "open", mine, signal),
  });
  const refresh = () => client.invalidateQueries({ queryKey: ["cases"] });
  const finish = useMutation({
    mutationFn: (a: PlannedAction) => completeAction(a.case_id, a.id),
    onSuccess: refresh,
  });
  const inScope = (actions.data ?? []).filter(
    (a) => scope.ids === null || scope.ids.has(a.asset_id),
  );
  const units = [...new Map(inScope.map((a) => [String(a.unit_id ?? ""), a.unit ?? "No unit"]))];
  const listed = inScope.filter((a) => !unit || String(a.unit_id ?? "") === unit);
  const rows = listed.filter((a) => done || inView(a, view, today));
  const plan = planOf(listed, today);
  const works = (a: PlannedAction) => may("work_on_cases", !!me && a.assignee_id === me.id);
  const owns = (a: PlannedAction) => a.owner_id === me?.id && may("work_on_cases", true);
  const card = (label: string, value: Planning, icon: string, tone?: "danger" | "warning") => ({
    label,
    value: plan[value],
    icon,
    tone: plan[value] > 0 ? tone : undefined,
    onClick: () => set("view", view === value ? "" : value),
    pressed: view === value,
  });
  return (
    <>
      <PageHeader
        title="Action plan"
        sub="What has to be done, on which equipment and by when"
        actions={
          <HowTo title="How the plan works">
            Every action of an open case is listed here, the earliest due first. An action without a
            date of its own takes the date of its case. The time to limit is the soonest forecast of
            the case&apos;s alerts: plan the work before its lower end. When the last action of a
            case is done, the case goes to monitoring.
          </HowTo>
        }
      />
      {!done && (
        <Kpis
          cols={4}
          label="Action plan summary"
          items={[
            card("Overdue", "overdue", ICONS.alert, "danger"),
            card("Due in 7 days", "week", ICONS.watch),
            card("Without a date", "undated", ICONS.unknown, "warning"),
            card("Without an owner", "unowned", ICONS.bell, "warning"),
          ]}
        />
      )}
      <Problems messages={finish.isError ? errorMessages(finish.error) : []} />
      <Panel
        className="fill"
        title={done ? `Actions done (${rows.length})` : `Open actions (${rows.length})`}
        actions={
          <span className="chips" style={{ alignItems: "center" }}>
            <label className="chk s13">
              <input
                type="checkbox"
                checked={mine}
                onChange={(e) => set("mine", e.target.checked ? "1" : "")}
              />
              <span>Mine only</span>
            </label>
            <label className="chk s13">
              <input
                type="checkbox"
                checked={done}
                onChange={(e) => set("status", e.target.checked ? "done" : "")}
              />
              <span>Show those done</span>
            </label>
            <select
              className="sl"
              aria-label="Unit"
              style={{ width: 180 }}
              value={unit}
              onChange={(e) => set("unit", e.target.value)}
            >
              <option value="">All units</option>
              {units.map(([id, name]) => (
                <option key={id} value={id}>
                  {name}
                </option>
              ))}
            </select>
          </span>
        }
      >
        {actions.isError ? (
          <Problems messages={errorMessages(actions.error)} />
        ) : !actions.data ? (
          <p className="sec s13">Loading…</p>
        ) : rows.length === 0 ? (
          <Empty>
            {done ? "No actions done yet." : "No open actions here."} Actions are added on a{" "}
            <Link to="/cases">case</Link>.
          </Empty>
        ) : (
          <div className="tw">
            <table className="tb">
              <thead>
                <tr>
                  <th>Due</th>
                  <th>Action</th>
                  <th>Equipment</th>
                  <th>Case</th>
                  <th>Time to limit</th>
                  <th>Owner</th>
                  <th className="r">Plan</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((a) => (
                  <tr key={a.id}>
                    <td className="num">
                      {a.due ? dayText(a.due) : "No date"}
                      <br />
                      {a.overdue ? (
                        <Pill tone="danger">Overdue</Pill>
                      ) : (
                        a.due_of_case && <span className="meta">date of the case</span>
                      )}
                    </td>
                    <td className="w">{a.description}</td>
                    <td>
                      <IdChip to={`/assets/${a.asset_id}`}>{a.asset_code}</IdChip>
                      <br />
                      <span className="meta">{a.unit}</span>
                    </td>
                    <td className="wn">
                      <Link to={`/cases/${a.case_id}`}>{a.case_number}</Link> {a.priority}
                      <br />
                      <span className="meta">{a.work_order ?? a.case_title}</span>
                    </td>
                    <td className="wn">{limitText(a)}</td>
                    <td className="wn">{a.owner ?? <span className="sec">Nobody</span>}</td>
                    <td className="r">
                      {a.status === "done" ? (
                        <span className="meta">
                          Done {a.done_at ? formatDay(new Date(a.done_at)) : ""}
                        </span>
                      ) : (
                        <span
                          className="chips"
                          style={{ justifyContent: "flex-end", flexWrap: "nowrap" }}
                        >
                          {works(a) && (
                            <button
                              className="btn btn-s btn-sm"
                              type="button"
                              aria-label={`Plan: ${a.description}`}
                              onClick={() => setEditing(a)}
                            >
                              Plan
                            </button>
                          )}
                          {(works(a) || owns(a)) && (
                            <button
                              className="btn btn-s btn-sm"
                              type="button"
                              aria-label={`Mark done: ${a.description}`}
                              disabled={finish.isPending}
                              onClick={() => finish.mutate(a)}
                            >
                              Mark done
                            </button>
                          )}
                        </span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>
      {editing && <PlanDialog action={editing} onClose={() => setEditing(null)} />}
    </>
  );
}

function PlanDialog({ action, onClose }: { action: PlannedAction; onClose: () => void }) {
  const client = useQueryClient();
  const [owner, setOwner] = useState<number | null>(action.owner_id);
  const [due, setDue] = useState(action.due_of_case ? "" : (action.due ?? ""));
  const people = useQuery({
    queryKey: ["cases", action.case_id, "people"],
    queryFn: ({ signal }) => fetchCasePeople(action.case_id, signal),
  });
  const save = useMutation({
    mutationFn: () => planAction(action.case_id, action.id, { owner_id: owner, due: due || null }),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ["cases"] });
      onClose();
    },
  });
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title={`Plan: ${action.description}`}
      footer={
        <>
          <button className="btn btn-s" type="button" onClick={onClose}>
            Cancel
          </button>
          <button
            className="btn btn-p"
            type="button"
            disabled={save.isPending}
            onClick={() => save.mutate()}
          >
            Save
          </button>
        </>
      }
    >
      <p className="sec s13">
        {action.asset_code}, case {action.case_number}. {limitText(action)}.
      </p>
      <div className="fg">
        <div className="fld">
          <label htmlFor="pl-o">Owner</label>
          <select
            id="pl-o"
            className="sl"
            value={owner ?? ""}
            onChange={(e) => setOwner(e.target.value ? Number(e.target.value) : null)}
          >
            <option value="">Nobody yet</option>
            {action.owner_id !== null && !people.data?.some((p) => p.id === action.owner_id) && (
              <option value={action.owner_id}>{action.owner}</option>
            )}
            {people.data?.map((p) => (
              <option key={p.id} value={p.id}>
                {p.display_name}
              </option>
            ))}
          </select>
        </div>
        <div className="fld">
          <label htmlFor="pl-d">Due</label>
          <input
            id="pl-d"
            className="in"
            type="date"
            value={due}
            onChange={(e) => setDue(e.target.value)}
          />
        </div>
      </div>
      <Problems messages={save.isError ? errorMessages(save.error) : []} />
    </Dialog>
  );
}
