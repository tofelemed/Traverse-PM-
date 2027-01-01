import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import {
  type Direction,
  type FailureMode,
  type FailureModeIn,
  type Need,
  type Task,
  saveMode,
} from "../../api/diagnostics";
import { type AssetType, fetchIsoReference, isAngle } from "../../api/registry";
import { useAnnounce } from "../../app/liveContext";
import { Icon, ICONS } from "../../components/ui";
import { UnsavedChanges } from "../../components/UnsavedChanges";
import { codeFrom, NEED } from "../diagnostics/diagnosticsModel";
import { Field, Problems } from "../registry/common";
import { toNumber } from "../../app/numbers";
import { DOERS, MACHINE_STATES, NO_DETAILS } from "../../app/work";

interface SymptomRow {
  role: string;
  direction: Direction;
  weight: string;
  need: Need;
}

interface TaskRow extends Omit<Task, "hours"> {
  hours: string;
}

const NEW_TASK: TaskRow = { ...NO_DETAILS, description: "", hours: "" };
const isBlank = (t: TaskRow) =>
  ![t.description, t.by, t.needs, t.parts, t.hours].some((v) => v?.trim());

export function ModeForm({
  type,
  mode,
  onDone,
}: {
  type: AssetType;
  mode: FailureMode | null;
  onDone: () => void;
}) {
  const client = useQueryClient();
  const announce = useAnnounce();
  const choices = type.roles.filter((r) => !isAngle(r));
  const [name, setName] = useState(mode?.name ?? "");
  const [iso, setIso] = useState(mode?.iso_code ?? "");
  const reference = useQuery({
    queryKey: ["reference", "iso14224"],
    queryFn: ({ signal }) => fetchIsoReference(signal),
    staleTime: Infinity,
  });
  const [description, setDescription] = useState(mode?.description ?? "");
  const [symptoms, setSymptoms] = useState<SymptomRow[]>(
    mode?.symptoms.map((s) => ({ ...s, weight: String(s.weight) })) ?? [
      { role: choices[0]?.code ?? "", direction: "up", weight: "1", need: "usual" },
    ],
  );
  const [tasks, setTasks] = useState<TaskRow[]>(
    mode?.tasks.map((t) => ({ ...t, hours: t.hours === null ? "" : String(t.hours) })) ?? [],
  );
  const [comment, setComment] = useState("");
  const [tried, setTried] = useState(false);
  const [initial] = useState(() => JSON.stringify({ name, iso, description, symptoms, tasks }));
  const body = (): FailureModeIn => ({
    asset_type: type.code,
    code: mode?.code ?? codeFrom(name),
    name: name.trim(),
    iso_code: iso.trim() || null,
    description: description.trim(),
    symptoms: symptoms.map((s) => ({
      role: s.role,
      direction: s.direction,
      weight: toNumber(s.weight),
      need: s.need,
    })),
    tasks: tasks
      .filter((t) => !isBlank(t))
      .map((t) => ({
        description: t.description.trim(),
        by: t.by,
        needs: t.needs,
        parts: t.parts?.trim() || null,
        hours: t.hours.trim() ? toNumber(t.hours) : null,
      })),
    comment: comment.trim(),
  });
  const save = useMutation({
    mutationFn: () => saveMode(body()),
    onSuccess: (saved) => {
      announce(`${saved.name} saved as version ${saved.version}`);
      void client.invalidateQueries({ queryKey: ["library"] });
      onDone();
    },
  });
  const change = (i: number, patch: Partial<SymptomRow>) =>
    setSymptoms(symptoms.map((x, j) => (j === i ? { ...x, ...patch } : x)));
  const roles = new Set(symptoms.map((s) => s.role));
  const problems = [
    ...(!name.trim() ? ["The name is required"] : []),
    ...(!mode && !codeFrom(name) ? ["The name needs letters or digits"] : []),
    ...(symptoms.length === 0 ? ["Give at least one symptom"] : []),
    ...(symptoms.length > 0 && symptoms.every((s) => s.need === "extra")
      ? ["Give at least one symptom that is not left out when it is not measured"]
      : []),
    ...(roles.size !== symptoms.length ? ["Each role may be used once"] : []),
    ...symptoms.flatMap((s, i) =>
      toNumber(s.weight) > 0 ? [] : [`Symptom ${i + 1}: the weight must be above 0`],
    ),
    ...tasks.flatMap((t, i) =>
      isBlank(t) || t.description.trim() ? [] : [`Task ${i + 1}: say what is to be done`],
    ),
    ...tasks.flatMap((t, i) =>
      !t.hours.trim() || toNumber(t.hours) > 0 ? [] : [`Task ${i + 1}: the hours are above 0`],
    ),
  ];
  const dirty =
    !save.isSuccess && JSON.stringify({ name, iso, description, symptoms, tasks }) !== initial;

  return (
    <section className="pnl registry-form" aria-labelledby="mode-form-title">
      <UnsavedChanges dirty={dirty} />
      <h2 id="mode-form-title" className="pt">
        {mode
          ? `Edit ${mode.name} (saves version ${mode.version + 1})`
          : `New failure mode for ${type.name.toLowerCase()}`}
      </h2>
      <form
        className="fg"
        onSubmit={(e) => {
          e.preventDefault();
          setTried(true);
          if (!problems.length) save.mutate();
        }}
      >
        <Field label="Name">
          <input className="in" value={name} onChange={(e) => setName(e.target.value)} />
        </Field>
        <Field label="ISO 14224 failure mode">
          <select className="sl" value={iso} onChange={(e) => setIso(e.target.value)}>
            <option value="">None applies</option>
            {(reference.data?.failure_modes ?? []).map((c) => (
              <option key={c.code} value={c.code}>
                {c.code}: {c.name}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Description">
          <input
            className="in"
            value={description}
            onChange={(e) => setDescription(e.target.value)}
          />
        </Field>
        <fieldset className="builder-wide builder-filters">
          <legend>Symptoms</legend>
          <div className="tw">
            <table className="tb">
              <thead>
                <tr>
                  <th>Role</th>
                  <th>Expected</th>
                  <th className="num">Weight</th>
                  <th>If not measured</th>
                  <th aria-label="Actions" />
                </tr>
              </thead>
              <tbody>
                {symptoms.map((s, i) => (
                  <tr key={i}>
                    <td>
                      <select
                        className="sl"
                        aria-label={`Role ${i + 1}`}
                        value={s.role}
                        onChange={(e) => change(i, { role: e.target.value })}
                      >
                        {choices.map((r) => (
                          <option key={r.code} value={r.code}>
                            {r.name}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td>
                      <select
                        className="sl"
                        aria-label={`Expected direction of symptom ${i + 1}`}
                        value={s.direction}
                        onChange={(e) => change(i, { direction: e.target.value as Direction })}
                      >
                        <option value="up">Rise</option>
                        <option value="down">Fall</option>
                        <option value="any">Any</option>
                      </select>
                    </td>
                    <td className="num">
                      <input
                        className="in num control-narrow"
                        aria-label={`Weight of symptom ${i + 1}`}
                        inputMode="decimal"
                        value={s.weight}
                        onChange={(e) => change(i, { weight: e.target.value })}
                      />
                    </td>
                    <td>
                      <select
                        className="sl"
                        aria-label={`If symptom ${i + 1} is not measured`}
                        value={s.need}
                        onChange={(e) => change(i, { need: e.target.value as Need })}
                      >
                        {Object.entries(NEED).map(([value, label]) => (
                          <option key={value} value={value}>
                            {label}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td className="r">
                      <button
                        type="button"
                        className="btn btn-s btn-sm"
                        aria-label={`Remove symptom ${i + 1}`}
                        onClick={() => setSymptoms(symptoms.filter((_, j) => j !== i))}
                      >
                        Remove
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <button
            type="button"
            className="btn btn-s btn-sm"
            onClick={() =>
              setSymptoms([
                ...symptoms,
                {
                  role: choices.find((r) => !roles.has(r.code))?.code ?? choices[0]!.code,
                  direction: "up",
                  weight: "1",
                  need: "usual",
                },
              ])
            }
          >
            Add a symptom
          </button>
        </fieldset>
        <fieldset className="builder-wide builder-filters">
          <legend>Recommended tasks</legend>
          {tasks.length > 0 && <TaskRows tasks={tasks} onChange={setTasks} />}
          <button
            type="button"
            className="btn btn-s btn-sm"
            onClick={() => setTasks([...tasks, NEW_TASK])}
          >
            Add a task
          </button>
        </fieldset>
        <Field label="Comment (kept with the version)">
          <input className="in" value={comment} onChange={(e) => setComment(e.target.value)} />
        </Field>
        <div className="builder-wide">
          <Problems problems={tried ? problems : []} error={save.error} />
          <div className="builder-buttons">
            <button type="button" className="btn btn-s" onClick={onDone}>
              Cancel
            </button>
            <button type="submit" className="btn btn-p" disabled={save.isPending}>
              Save
            </button>
          </div>
        </div>
      </form>
    </section>
  );
}

function TaskRows({
  tasks,
  onChange,
}: {
  tasks: readonly TaskRow[];
  onChange: (tasks: TaskRow[]) => void;
}) {
  const set = (i: number, next: Partial<TaskRow>) =>
    onChange(tasks.map((t, j) => (j === i ? { ...t, ...next } : t)));
  const text = (i: number, key: "description" | "parts" | "hours", label: string) => (
    <input
      className="in"
      aria-label={`${label} ${i + 1}`}
      inputMode={key === "hours" ? "decimal" : undefined}
      value={tasks[i]![key] ?? ""}
      onChange={(e) => set(i, { [key]: e.target.value })}
    />
  );
  const choice = (i: number, key: "by" | "needs", label: string, options: readonly string[]) => (
    <select
      className="sl"
      aria-label={`${label} ${i + 1}`}
      value={tasks[i]![key] ?? ""}
      onChange={(e) => set(i, { [key]: e.target.value || null })}
    >
      <option value="">—</option>
      {options.map((o) => (
        <option key={o}>{o}</option>
      ))}
    </select>
  );
  return (
    <div className="tw">
      <table className="tb task-rows">
        <thead>
          <tr>
            <th>Task</th>
            <th>By</th>
            <th>Needs</th>
            <th className="num">Hours</th>
            <th>Parts</th>
            <th aria-label="Remove" />
          </tr>
        </thead>
        <tbody>
          {tasks.map((_, i) => (
            <tr key={i}>
              <td>{text(i, "description", "Task")}</td>
              <td>{choice(i, "by", "Who does task", DOERS)}</td>
              <td>{choice(i, "needs", "Equipment state for task", MACHINE_STATES)}</td>
              <td>{text(i, "hours", "Hours of task")}</td>
              <td>{text(i, "parts", "Parts for task")}</td>
              <td className="r">
                <button
                  type="button"
                  className="iconbtn"
                  aria-label={`Remove task ${i + 1}`}
                  onClick={() => onChange(tasks.filter((_, j) => j !== i))}
                >
                  <Icon d={ICONS.close} size={16} />
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
