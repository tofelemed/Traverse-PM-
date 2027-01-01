import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import {
  type Direction,
  type FailureMode,
  type FailureModeIn,
  saveMode,
} from "../../api/diagnostics";
import { type AssetType, fetchIsoReference } from "../../api/registry";
import { useAnnounce } from "../../app/liveContext";
import { UnsavedChanges } from "../../components/UnsavedChanges";
import { codeFrom } from "../diagnostics/diagnosticsModel";
import { Field, Problems } from "../registry/common";
import { toNumber } from "../../app/numbers";

interface SymptomRow {
  role: string;
  direction: Direction;
  weight: string;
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
      { role: type.roles[0]?.code ?? "", direction: "up", weight: "1" },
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
  const roles = new Set(symptoms.map((s) => s.role));
  const problems = [
    ...(!name.trim() ? ["The name is required"] : []),
    ...(!mode && !codeFrom(name) ? ["The name needs letters or digits"] : []),
    ...(symptoms.length === 0 ? ["Give at least one symptom"] : []),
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
          {symptoms.map((s, i) => (
            <div key={i} className="builder-row">
              <label className="fld fld-inline">
                <span>Role {i + 1}</span>
                <select
                  className="in"
                  value={s.role}
                  onChange={(e) =>
                    setSymptoms(
                      symptoms.map((x, j) => (j === i ? { ...x, role: e.target.value } : x)),
                    )
                  }
                >
                  {type.roles.map((r) => (
                    <option key={r.code} value={r.code}>
                      {r.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="fld fld-inline">
                <span>Expected</span>
                <select
                  className="in"
                  aria-label={`Expected direction of symptom ${i + 1}`}
                  value={s.direction}
                  onChange={(e) =>
                    setSymptoms(
                      symptoms.map((x, j) =>
                        j === i ? { ...x, direction: e.target.value as Direction } : x,
                      ),
                    )
                  }
                >
                  <option value="up">Rise</option>
                  <option value="down">Fall</option>
                  <option value="any">Any</option>
                </select>
              </label>
              <label className="fld fld-inline">
                <span>Weight</span>
                <input
                  className="in control-narrow"
                  aria-label={`Weight of symptom ${i + 1}`}
                  inputMode="decimal"
                  value={s.weight}
                  onChange={(e) =>
                    setSymptoms(
                      symptoms.map((x, j) => (j === i ? { ...x, weight: e.target.value } : x)),
                    )
                  }
                />
              </label>
              <button
                type="button"
                className="btn btn-s btn-sm"
                onClick={() => setSymptoms(symptoms.filter((_, j) => j !== i))}
              >
                Remove symptom {i + 1}
              </button>
            </div>
          ))}
          <button
            type="button"
            className="btn btn-s btn-sm"
            onClick={() =>
              setSymptoms([
                ...symptoms,
                {
                  role: type.roles.find((r) => !roles.has(r.code))?.code ?? type.roles[0]!.code,
                  direction: "up",
                  weight: "1",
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
