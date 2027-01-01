import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import {
  type PlannedAction,
  completeAction,
  reopenAction,
  fetchActions,
  fetchCasePeople,
  planAction,
} from "../../api/cases";
import { errorMessages } from "../../api/client";
import { useCan } from "../../app/permissions";
import { useScope } from "../../app/scope";
import { useMe } from "../../app/session";
import {
  Badge,
  Dialog,
  Empty,
  HowTo,
  RecordLink,
  Kpis,
  PageHeader,
  Panel,
  Pill,
  Problems,
} from "../../components/ui";
import { Count, FilterBar, FilterCheck, FilterSelect } from "../../components/filters";
import { dayText, formatDay } from "../../app/format";
import { ActBy } from "../../components/ActBy";
import { known } from "../../components/readState";
import { unread } from "../../components/unread";
import { type Planning, inView, limitText, planOf } from "./actionsModel";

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
  const undo = useMutation({
    mutationFn: (a: PlannedAction) => reopenAction(a.case_id, a.id),
    onSuccess: refresh,
  });
  const finish = useMutation({
    mutationFn: (a: PlannedAction) => completeAction(a.case_id, a.id),
    onSuccess: () => {
      undo.reset();
      return refresh();
    },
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
  const card = (label: string, value: Planning, tone?: "danger" | "warning") => ({
    label,
    value: known(actions, plan[value]),
    tone: plan[value] > 0 ? tone : undefined,
    onClick: () => set("view", view === value ? "" : value),
    pressed: view === value,
  });
  return (
    <>
      <PageHeader
        title="Action plan"
        actions={
          <HowTo title="How the plan works">
            Actions of open cases, the most pressing first. Act by: the earliest the limit may be
            reached, less the days for parts and crew. An action without a date takes the date of
            its case.
          </HowTo>
        }
      />
      {!done && (
        <Kpis
          cols={4}
          label="Action plan summary"
          items={[
            card("Overdue", "overdue", "danger"),
            card("Due in 7 days", "week"),
            card("Without a date", "undated", "warning"),
            card("Without an owner", "unowned", "warning"),
          ]}
        />
      )}
      <Problems
        messages={[finish, undo].flatMap((m) => (m.isError ? errorMessages(m.error) : []))}
      />
      {finish.isSuccess && !undo.isSuccess && (
        <div className="notice ok" role="status">
          Done: {finish.variables.description}{" "}
          <button
            className="btn btn-s btn-sm"
            type="button"
            disabled={undo.isPending}
            onClick={() => undo.mutate(finish.variables)}
          >
            Undo
          </button>
        </div>
      )}
      <Panel>
        <FilterBar
          onClear={
            (unit || mine || done || view !== "all") && (() => setParams({}, { replace: true }))
          }
          end={<Count shown={known(actions, rows.length)} what="actions" />}
        >
          <FilterSelect
            label="Unit"
            value={unit}
            options={units.map(([value, label]) => ({ value, label }))}
            onChange={(v) => set("unit", v)}
          />
          <FilterSelect
            label="Status"
            all="Open"
            value={done ? "done" : ""}
            options={[{ value: "done", label: "Done" }]}
            onChange={(v) => set("status", v)}
          />
          <FilterCheck
            label="Mine only"
            checked={mine}
            onChange={(v) => set("mine", v ? "1" : "")}
          />
        </FilterBar>
        {!actions.data ? (
          unread([actions])
        ) : rows.length === 0 ? (
          <Empty>
            {done ? "No actions done yet." : "No open actions here."} Actions are added on a{" "}
            <Link to="/cases">case</Link>.
          </Empty>
        ) : (
          <div className="tw">
            <table className="tb keep-last">
              <thead>
                <tr>
                  <th>Due</th>
                  <th>Action</th>
                  <th>Equipment</th>
                  <th>Case</th>
                  <th>Work order</th>
                  <th>Act by</th>
                  <th>Owner</th>
                  <th>
                    <span className="sr">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {rows.map((a) => (
                  <tr key={a.id}>
                    <td>
                      {a.due ? dayText(a.due) : <span className="sec">No date</span>}{" "}
                      {a.overdue && <Pill tone="danger">Overdue</Pill>}
                    </td>
                    <td className="w">{a.description}</td>
                    <td>
                      <RecordLink to={`/assets/${a.asset_id}`}>{a.asset_code}</RecordLink>
                    </td>
                    <td>
                      <RecordLink to={`/cases/${a.case_id}`}>{a.case_number}</RecordLink>{" "}
                      <Badge>{a.priority}</Badge>
                    </td>
                    <td>{a.work_order ?? "—"}</td>
                    <td>{a.act_by ? <ActBy of={a} due={a.due} /> : "—"}</td>
                    <td>{a.owner ?? <span className="sec">Nobody</span>}</td>
                    <td className="r">
                      {a.status === "done" ? (
                        <span className="meta">
                          Done {a.done_at ? formatDay(new Date(a.done_at)) : ""}
                        </span>
                      ) : (
                        <span className="acts">
                          {works(a) && (
                            <button
                              className="btn btn-s"
                              type="button"
                              aria-label={`Plan: ${a.description}`}
                              onClick={() => setEditing(a)}
                            >
                              Plan
                            </button>
                          )}
                          {(works(a) || owns(a)) && (
                            <button
                              className="btn btn-s"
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
