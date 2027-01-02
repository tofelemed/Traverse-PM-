import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { type PlannedAction, completeAction, reopenAction, fetchActions } from "../../api/cases";
import { errorMessages } from "../../api/client";
import { useCan } from "../../app/permissions";
import { useScope } from "../../app/scope";
import { useMe } from "../../app/session";
import {
  Badge,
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
import { DOERS, taskText } from "../../app/work";
import { ActBy } from "../../components/ActBy";
import { known } from "../../components/readState";
import { unread } from "../../components/unread";
import { type Planning, hoursOf, inView, limitText, planOf } from "./actionsModel";
import { PlanDialog } from "./PlanDialog";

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
  const needs = params.get("needs") ?? "";
  const by = params.get("by") ?? "";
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
  const listed = inScope.filter(
    (a) =>
      (!unit || String(a.unit_id ?? "") === unit) &&
      (!needs || a.needs === needs) &&
      (!by || a.by === by),
  );
  const rows = listed.filter((a) => done || inView(a, view, today));
  const plan = planOf(listed, today);
  const hours = hoursOf(rows);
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
          label="Action plan summary"
          items={[
            card("Overdue", "overdue", "danger"),
            card("Due in 7 days", "week"),
            card("Without a date", "undated", "warning"),
            card("Without an owner", "unowned", "warning"),
            {
              label: hours.open && hours.sum ? `Hours, ${hours.open} not estimated` : "Hours",
              value: known(actions, hours.sum ? hours.sum.toLocaleString() : "—"),
            },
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
            (unit || needs || by || mine || done || view !== "all") &&
            (() => setParams({}, { replace: true }))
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
          <FilterSelect
            label="Needs"
            value={needs}
            options={["Running", "Stopped"]}
            onChange={(v) => set("needs", v)}
          />
          <FilterSelect label="Done by" value={by} options={DOERS} onChange={(v) => set("by", v)} />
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
            <table className="tb">
              <thead>
                <tr>
                  <th>Due</th>
                  <th>Action</th>
                  <th>Equipment</th>
                  <th>Case</th>
                  <th>Work order</th>
                  <th style={{ whiteSpace: "nowrap" }}>Act by</th>
                  <th className="num only-wide">Hours</th>
                  <th className="only-wide">Owner</th>
                  <th>
                    <span className="sr">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {rows.map((a) => (
                  <tr key={a.id}>
                    <td className="nm">
                      {/* A pill may take the next line, the day and its month stay together. */}
                      {a.due ? (
                        dayText(a.due).replace(" ", "\u00a0")
                      ) : (
                        <span className="sec">No date</span>
                      )}{" "}
                      {a.overdue && <Pill tone="danger">Overdue</Pill>}
                    </td>
                    <td className="w">
                      {a.description}{" "}
                      <span className="meta whole">{taskText({ ...a, hours: null })}</span>
                    </td>
                    <td>
                      <RecordLink to={`/assets/${a.asset_id}`}>{a.asset_code}</RecordLink>
                    </td>
                    <td>
                      <RecordLink to={`/cases/${a.case_id}`}>{a.case_number}</RecordLink>{" "}
                      <Badge>{a.priority}</Badge>
                    </td>
                    <td>{a.work_order ?? "—"}</td>
                    <td>{a.act_by ? <ActBy of={a} due={a.due} /> : "—"}</td>
                    <td className="num only-wide">{a.hours?.toLocaleString() ?? "—"}</td>
                    <td className="only-wide">{a.owner ?? <span className="sec">Nobody</span>}</td>
                    <td className="r">
                      {a.status === "done" ? (
                        <span className="meta">
                          Done {a.done_at ? formatDay(new Date(a.done_at)) : ""}
                        </span>
                      ) : (
                        <span className="acts stack">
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
      {editing && (
        <PlanDialog
          caseId={editing.case_id}
          action={editing}
          due={editing.due_of_case ? null : editing.due}
          onClose={() => setEditing(null)}
        >
          <p className="sec s13">
            {editing.asset_code}, case {editing.case_number}. {limitText(editing)}.
          </p>
        </PlanDialog>
      )}
    </>
  );
}
