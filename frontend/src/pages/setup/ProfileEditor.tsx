import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { errorMessages } from "../../api/client";
import { type ImportProfile, type ReadSettings, fetchUnits, saveProfile } from "../../api/profiles";
import type { Tag } from "../../api/types";
import { Dialog, Problems } from "../../components/ui";
import { ReadSettingsFields } from "./ReadSettingsFields";
import {
  type AliasRow,
  type ProfileForm,
  type UnitRow,
  profileBody,
  profileForm,
  profileProblems,
} from "./profileForm";

/**
 * Create or change an import profile: how one data source's history files are read, what
 * the file calls each tag (aliases) and which units it records them in. `names` adds alias
 * rows to fill in, such as the tag names a check could not find in the registry.
 */
export function ProfileEditor({
  profile,
  sources,
  tags,
  names,
  source,
  settings,
  onClose,
  onSaved,
}: {
  profile: ImportProfile | null;
  sources: readonly string[];
  tags: readonly Tag[];
  names?: readonly string[];
  source?: string;
  settings?: ReadSettings;
  onClose: () => void;
  onSaved?: (saved: ImportProfile) => void;
}) {
  const [form, setForm] = useState<ProfileForm>(() =>
    profileForm(profile, { source: source ?? sources[0] ?? "", settings, names }),
  );
  const [tried, setTried] = useState(false);
  const units = useQuery({
    queryKey: ["import-profiles", "units"],
    queryFn: ({ signal }) => fetchUnits(signal),
    staleTime: Infinity,
  });
  const client = useQueryClient();
  const problems = profileProblems(form);
  const save = useMutation({
    mutationFn: () => saveProfile(profileBody(form), profile?.id ?? null),
    onSuccess: async (saved) => {
      await client.invalidateQueries({ queryKey: ["import-profiles"] });
      onSaved?.(saved);
      onClose();
    },
  });
  const ofSource = tags
    .filter((t) => t.source === form.source)
    .sort((a, b) => a.source_name.localeCompare(b.source_name));
  const unitOf = (name: string) => ofSource.find((t) => t.source_name === name)?.unit ?? "";
  const set = <K extends keyof ProfileForm>(key: K, value: ProfileForm[K]) =>
    setForm((f) => ({ ...f, [key]: value }));
  const setAlias = (i: number, patch: Partial<AliasRow>) =>
    set(
      "aliases",
      form.aliases.map((a, j) => (j === i ? { ...a, ...patch } : a)),
    );
  const setUnit = (i: number, patch: Partial<UnitRow>) =>
    set(
      "units",
      form.units.map((u, j) => (j === i ? { ...u, ...patch } : u)),
    );
  const tagOptions = (
    <>
      <option value="">Choose a tag</option>
      {ofSource.map((t) => (
        <option key={t.id} value={t.source_name}>
          {t.source_name}
          {t.description ? ` (${t.description})` : ""}
        </option>
      ))}
    </>
  );

  return (
    <Dialog
      open
      wide
      onOpenChange={(o) => !o && onClose()}
      title={profile ? `Edit import profile ${profile.name}` : "New import profile"}
      footer={
        <>
          <button className="btn btn-s" type="button" onClick={onClose}>
            Cancel
          </button>
          <button
            className="btn btn-p"
            type="button"
            disabled={save.isPending}
            onClick={() => {
              setTried(true);
              if (!problems.length) save.mutate();
            }}
          >
            Save profile
          </button>
        </>
      }
    >
      <div className="fg">
        <div className="fld">
          <label htmlFor="pe-name">Profile name</label>
          <input
            id="pe-name"
            className="in"
            value={form.name}
            placeholder="For example: DCS export (Site B)"
            onChange={(e) => set("name", e.target.value)}
          />
        </div>
        <div className="fld">
          <label htmlFor="pe-src">Data source the tags belong to</label>
          <select
            id="pe-src"
            className="sl"
            value={form.source}
            onChange={(e) => set("source", e.target.value)}
          >
            {sources.length === 0 && <option value="">No data sources yet</option>}
            {sources.map((s) => (
              <option key={s}>{s}</option>
            ))}
          </select>
        </div>
        <div className="fld span2">
          <label htmlFor="pe-desc">Description (optional)</label>
          <input
            id="pe-desc"
            className="in"
            value={form.description}
            placeholder="Which system writes these files, and how they are exported"
            onChange={(e) => set("description", e.target.value)}
          />
        </div>
      </div>

      <fieldset className="te-set">
        <legend>How the files are written</legend>
        <ReadSettingsFields value={form.settings} onChange={(s) => set("settings", s)} />
      </fieldset>

      <fieldset className="te-set">
        <legend>Tag names in the file</legend>
        <p className="sec s13">
          Where the file names a tag differently from the registry. Names that already match need no
          alias.
        </p>
        {form.aliases.length > 0 && (
          <div className="tw">
            <table className="tb">
              <thead>
                <tr>
                  <th>Name in the file</th>
                  <th>Registry tag</th>
                  <th aria-label="Actions" />
                </tr>
              </thead>
              <tbody>
                {form.aliases.map((a, i) => (
                  <tr key={i}>
                    <td>
                      <input
                        className="in mono"
                        aria-label={`Alias ${i + 1}: name in the file`}
                        value={a.file}
                        onChange={(e) => setAlias(i, { file: e.target.value })}
                      />
                    </td>
                    <td>
                      <select
                        className="sl mono"
                        aria-label={`Alias ${i + 1}: registry tag`}
                        value={a.tag}
                        onChange={(e) => setAlias(i, { tag: e.target.value })}
                      >
                        {tagOptions}
                      </select>
                    </td>
                    <td style={{ textAlign: "right" }}>
                      <button
                        className="btn btn-s btn-sm"
                        type="button"
                        onClick={() =>
                          set(
                            "aliases",
                            form.aliases.filter((_, j) => j !== i),
                          )
                        }
                      >
                        Remove
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <div>
          <button
            className="btn btn-s btn-sm"
            type="button"
            onClick={() => set("aliases", [...form.aliases, { file: "", tag: "" }])}
          >
            Add an alias
          </button>
        </div>
      </fieldset>

      <fieldset className="te-set">
        <legend>Units in the file</legend>
        <p className="sec s13">
          Where the file records a tag in other units than the registry, values are converted on the
          way in.
        </p>
        {form.units.length > 0 && (
          <div className="tw">
            <table className="tb">
              <thead>
                <tr>
                  <th>Registry tag</th>
                  <th>Registry unit</th>
                  <th>In the file</th>
                  <th aria-label="Actions" />
                </tr>
              </thead>
              <tbody>
                {form.units.map((u, i) => (
                  <tr key={i}>
                    <td>
                      <select
                        className="sl mono"
                        aria-label={`Unit rule ${i + 1}: registry tag`}
                        value={u.tag}
                        onChange={(e) => setUnit(i, { tag: e.target.value })}
                      >
                        {tagOptions}
                      </select>
                    </td>
                    <td className="sec">{unitOf(u.tag) || "none"}</td>
                    <td>
                      <div className="te-rule">
                        <select
                          className="sl"
                          aria-label={`Unit rule ${i + 1}: unit in the file`}
                          value={u.mode === "custom" ? "__custom" : u.from_unit}
                          onChange={(e) =>
                            e.target.value === "__custom"
                              ? setUnit(i, { mode: "custom" })
                              : setUnit(i, { mode: "unit", from_unit: e.target.value })
                          }
                        >
                          <option value="">Choose a unit</option>
                          {(units.data ?? []).map((name) => (
                            <option key={name} value={name}>
                              {name}
                            </option>
                          ))}
                          <option value="__custom">Custom scale and offset</option>
                        </select>
                        {u.mode === "custom" && (
                          <>
                            <span>×</span>
                            <input
                              className="in num"
                              aria-label={`Unit rule ${i + 1}: scale`}
                              value={u.scale}
                              onChange={(e) => setUnit(i, { scale: e.target.value })}
                            />
                            <span>+</span>
                            <input
                              className="in num"
                              aria-label={`Unit rule ${i + 1}: offset`}
                              value={u.offset}
                              onChange={(e) => setUnit(i, { offset: e.target.value })}
                            />
                          </>
                        )}
                      </div>
                    </td>
                    <td style={{ textAlign: "right" }}>
                      <button
                        className="btn btn-s btn-sm"
                        type="button"
                        onClick={() =>
                          set(
                            "units",
                            form.units.filter((_, j) => j !== i),
                          )
                        }
                      >
                        Remove
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <div>
          <button
            className="btn btn-s btn-sm"
            type="button"
            onClick={() =>
              set("units", [
                ...form.units,
                { tag: "", mode: "unit", from_unit: "", scale: "1", offset: "0" },
              ])
            }
          >
            Add a unit rule
          </button>
        </div>
      </fieldset>

      <Problems messages={tried ? problems : []} />
      <Problems messages={save.isError ? errorMessages(save.error) : []} />
    </Dialog>
  );
}
