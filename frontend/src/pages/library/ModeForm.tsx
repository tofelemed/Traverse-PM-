import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import {
  type Direction,
  type FailureMode,
  type FailureModeIn,
  type Need,
  saveMode,
} from "../../api/diagnostics";
import { type AssetType, fetchIsoReference, isAngle } from "../../api/registry";
import { useAnnounce } from "../../app/liveContext";
import { UnsavedChanges } from "../../components/UnsavedChanges";
import { codeFrom, NEED } from "../diagnostics/diagnosticsModel";
import { Field, Problems } from "../registry/common";
import { toNumber } from "../../app/numbers";

interface SymptomRow {
  role: string;
  direction: Direction;
  weight: string;
  need: Need;
}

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
  const [tasks, setTasks] = useState(mode?.tasks.join("\n") ?? "");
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
      .split("\n")
      .map((t) => t.trim())
      .filter(Boolean),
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
        <Field label="Recommended tasks (one per line)">
          <textarea
            className="in"
            rows={4}
            value={tasks}
            onChange={(e) => setTasks(e.target.value)}
          />
        </Field>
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
